"""Core TUS protocol handler — port of tusd/pkg/handler/unrouted_handler.go.

Framework-agnostic: operates on TusRequest/TusResponse.
Implements POST (creation), HEAD (offset), PATCH (upload), GET (download),
DELETE (termination), OPTIONS (capabilities).
"""

from __future__ import annotations

import base64
import logging
import re
from datetime import datetime, timezone, timedelta
from typing import Any

from tus_py_server.body_reader import BodyReader
from tus_py_server.config import TusConfig
from tus_py_server.errors import (
    ErrInvalidContentType,
    ErrInvalidConcat,
    ErrInvalidOffset,
    ErrInvalidUploadLength,
    ErrMaxSizeExceeded,
    ErrMismatchOffset,
    ErrModifyFinal,
    ErrOriginNotAllowed,
    ErrSizeExceeded,
    ErrUploadLengthAlreadySet,
    ErrUploadLengthAndDeferLength,
    ErrUploadLengthTooSmall,
    ErrUploadNotFinished,
    ErrUnsupportedVersion,
    TusError,
)
from tus_py_server.http import TusRequest, TusResponse
from tus_py_server.protocols import (
    ConcatableUpload,
    DataStore,
    FileInfo,
    LengthDeclarableUpload,
    Locker,
    TerminatableUpload,
    Upload,
)

logger = logging.getLogger(__name__)

TUS_VERSION = "1.0.0"
_SAFE_CONTENT_TYPES = frozenset({
    "image/png", "image/jpeg", "image/gif", "image/webp",
    "video/mp4", "video/webm", "audio/mpeg", "audio/wav", "audio/ogg",
})
_FILENAME_UNSAFE = re.compile(r'["\\\n\r]')


def _parse_metadata(header: str) -> dict[str, str]:
    meta: dict[str, str] = {}
    if not header:
        return meta
    for pair in header.split(","):
        pair = pair.strip()
        if not pair:
            continue
        parts = pair.split(" ", 1)
        key = parts[0]
        if len(parts) == 2:
            try:
                meta[key] = base64.b64decode(parts[1]).decode("utf-8", errors="replace")
            except Exception:
                # Invalid base64 → drop the key entirely (matches tusd behavior)
                continue
        else:
            meta[key] = ""
    return meta


def _serialize_metadata(meta: dict[str, str]) -> str:
    parts = []
    for k, v in meta.items():
        if v:
            parts.append(f"{k} {base64.b64encode(v.encode()).decode()}")
        else:
            parts.append(k)
    return ",".join(parts)


def _sanitize_filename(name: str) -> str:
    return _FILENAME_UNSAFE.sub("_", name)


def _tus_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    h: dict[str, str] = {
        "Tus-Resumable": TUS_VERSION,
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if extra:
        h.update(extra)
    return h


def _extract_id(path: str, base_path: str) -> str:
    prefix = base_path if base_path.endswith("/") else base_path + "/"
    if path.startswith(prefix):
        uid = path[len(prefix):]
        if uid:
            return uid
    # Strict: only accept paths under base_path
    raise TusError(404, "upload not found")


def _expiration_header(config: TusConfig) -> str | None:
    if config.expiration > 0:
        expires = datetime.now(timezone.utc) + timedelta(seconds=config.expiration)
        return expires.strftime("%a, %d %b %Y %H:%M:%S GMT")
    return None


class TusHandler:
    """Framework-agnostic TUS protocol handler.

    Operates on :class:`TusRequest` / :class:`TusResponse`.
    Use an adapter (ASGI, FastAPI, etc.) to bridge your framework.
    """

    def __init__(
        self,
        store: DataStore,
        config: TusConfig,
        locker: Locker | None = None,
        supports_terminate: bool = True,
        supports_concat: bool = False,
        supports_length_defer: bool = True,
    ):
        self.store = store
        self.config = config
        self.locker = locker
        self.supports_terminate = supports_terminate and not config.disable_termination
        self.supports_concat = supports_concat
        self.supports_length_defer = supports_length_defer

    def extensions(self) -> list[str]:
        ext = ["creation", "creation-with-upload"]
        if self.supports_terminate:
            ext.append("termination")
        if self.supports_concat:
            ext.append("concatenation")
        if self.supports_length_defer:
            ext.append("creation-defer-length")
        if self.config.expiration > 0:
            ext.append("expiration")
        return ext

    async def handle(self, request: TusRequest) -> TusResponse:
        """Route a request to the appropriate handler. Catches TusError."""
        try:
            method = request.method.upper()

            # P0: X-HTTP-Method-Override support
            if method == "POST":
                override = request.header("x-http-method-override")
                if override:
                    method = override.upper()

            # CORS handling
            resp_headers: dict[str, str] = {}
            origin = request.header("origin")
            cors = self.config.cors
            if not cors.disable and origin:
                if not cors.allow_origin.search(origin):
                    raise ErrOriginNotAllowed()
                resp_headers["Access-Control-Allow-Origin"] = origin
                resp_headers["Vary"] = "Origin"
                if cors.allow_credentials:
                    resp_headers["Access-Control-Allow-Credentials"] = "true"
                if method == "OPTIONS":
                    resp_headers["Access-Control-Allow-Methods"] = cors.allow_methods
                    resp_headers["Access-Control-Allow-Headers"] = cors.allow_headers
                    resp_headers["Access-Control-Max-Age"] = cors.max_age
                else:
                    resp_headers["Access-Control-Expose-Headers"] = cors.expose_headers

            if method == "OPTIONS":
                resp = await self.options(request)
            elif method == "POST":
                resp = await self.post_file(request)
            elif method == "HEAD":
                resp = await self.head_file(request)
            elif method == "PATCH":
                resp = await self.patch_file(request)
            elif method == "GET":
                resp = await self.get_file(request)
            elif method == "DELETE":
                resp = await self.delete_file(request)
            else:
                resp = TusResponse(status_code=405, headers=_tus_headers())

            # Merge CORS headers into response
            if resp_headers:
                for k, v in resp_headers.items():
                    resp.headers.setdefault(k, v)

            return resp
        except TusError as e:
            return TusResponse(status_code=e.status_code, body=e.message.encode(),
                               headers=_tus_headers())

    # ── OPTIONS ──────────────────────────────────────────────────────────────

    async def options(self, request: TusRequest) -> TusResponse:
        headers = _tus_headers({
            "Tus-Version": TUS_VERSION,
            "Tus-Extension": ",".join(self.extensions()),
        })
        if self.config.max_size > 0:
            headers["Tus-Max-Size"] = str(self.config.max_size)
        return TusResponse(status_code=204, headers=headers)

    # ── POST (creation) ─────────────────────────────────────────────────────

    async def post_file(self, request: TusRequest) -> TusResponse:
        self._check_tus_version(request)

        concat_header = request.header("upload-concat")
        is_final = concat_header.startswith("final;")
        is_partial = concat_header == "partial"

        size_is_deferred = request.header("upload-defer-length") == "1"
        has_length = bool(request.header("upload-length"))

        # P0: reject Upload-Length + Upload-Defer-Length together
        if size_is_deferred and has_length:
            raise ErrUploadLengthAndDeferLength()

        size = 0
        if not size_is_deferred and not is_final:
            length_str = request.header("upload-length")
            if not length_str or not length_str.isdigit():
                raise ErrInvalidUploadLength()
            size = int(length_str)
            if self.config.max_size > 0 and size > self.config.max_size:
                raise ErrMaxSizeExceeded()

        metadata = _parse_metadata(request.header("upload-metadata"))

        info = FileInfo(size=size, size_is_deferred=size_is_deferred, metadata=metadata,
                        is_partial=is_partial, is_final=is_final)

        partial_ids: list[str] = []
        if is_final:
            parts = concat_header[len("final;"):].strip()
            partial_ids = [p.strip().rsplit("/", 1)[-1] for p in parts.split(" ") if p.strip()]
            if not partial_ids:
                raise ErrInvalidConcat()
            info.partial_uploads = partial_ids

        if self.config.pre_create_callback:
            changes = await self.config.pre_create_callback(info)
            if changes:
                if changes.id:
                    info.id = changes.id
                if changes.metadata is not None:
                    info.metadata = changes.metadata
                if changes.storage is not None:
                    info.storage = changes.storage

        upload = await self.store.new_upload(info)
        created_info = await upload.get_info()

        if is_final and partial_ids:
            await self._concat(upload, created_info, partial_ids)
            created_info = await upload.get_info()

        headers_out: dict[str, str] = {}

        # Expiration header
        exp = _expiration_header(self.config)
        if exp:
            headers_out["Upload-Expires"] = exp

        # Creation-with-upload
        if (not is_final and self.config.creation_with_upload
                and request.header("content-type") == "application/offset+octet-stream"
                and request.body_stream is not None):
            await self._write_chunk(request, upload, created_info)
            created_info = await upload.get_info()
            headers_out["Upload-Offset"] = str(created_info.offset)

        upload_url = f"{self.config.base_path.rstrip('/')}/{created_info.id}"
        headers_out["Location"] = upload_url

        resp = TusResponse(status_code=201, headers=_tus_headers(headers_out))

        # P0: call finish_upload AND fire hook when complete on POST
        if self._is_complete(created_info):
            await upload.finish_upload()
            await self._fire_finish(created_info)

        return resp

    # ── HEAD (offset query) ──────────────────────────────────────────────────

    async def head_file(self, request: TusRequest) -> TusResponse:
        # P0: skip version check for HEAD (browsers may visit)
        upload_id = _extract_id(request.path, self.config.base_path)

        lock = None
        if self.locker:
            lock = self.locker.new_lock(upload_id)
            await lock.lock(lambda: None)

        try:
            upload = await self.store.get_upload(upload_id)
            info = await upload.get_info()
        finally:
            if lock:
                await lock.unlock()

        headers: dict[str, str] = {"Upload-Offset": str(info.offset)}
        if not info.size_is_deferred:
            headers["Upload-Length"] = str(info.size)
            headers["Content-Length"] = str(info.size)
        else:
            headers["Upload-Defer-Length"] = "1"
        if info.metadata:
            headers["Upload-Metadata"] = _serialize_metadata(info.metadata)
        if info.is_partial:
            headers["Upload-Concat"] = "partial"
        if info.is_final:
            parts = " ".join(f"{self.config.base_path.rstrip('/')}/{p}" for p in info.partial_uploads)
            headers["Upload-Concat"] = f"final;{parts}"

        return TusResponse(status_code=200, headers=_tus_headers(headers))

    # ── PATCH (upload chunk) ─────────────────────────────────────────────────

    async def patch_file(self, request: TusRequest) -> TusResponse:
        self._check_tus_version(request)

        if request.header("content-type") != "application/offset+octet-stream":
            raise ErrInvalidContentType()

        upload_id = _extract_id(request.path, self.config.base_path)

        lock = None
        if self.locker:
            lock = self.locker.new_lock(upload_id)
            await lock.lock(lambda: None)

        try:
            upload = await self.store.get_upload(upload_id)
            info = await upload.get_info()

            if info.is_final:
                raise ErrModifyFinal()

            # Handle deferred length declaration
            length_header = request.header("upload-length")
            if length_header and length_header.isdigit():
                declared = int(length_header)
                if not info.size_is_deferred:
                    raise ErrUploadLengthAlreadySet()
                if declared < info.offset:
                    raise ErrUploadLengthTooSmall()
                if self.config.max_size > 0 and declared > self.config.max_size:
                    raise ErrMaxSizeExceeded()
                if isinstance(upload, LengthDeclarableUpload):
                    await upload.declare_length(declared)
                    info = await upload.get_info()

            offset_str = request.header("upload-offset")
            if not offset_str or not offset_str.isdigit():
                raise ErrInvalidOffset()
            offset = int(offset_str)
            if offset != info.offset:
                raise ErrMismatchOffset()

            await self._write_chunk(request, upload, info)
            info = await upload.get_info()

            # P2: post_receive callback
            if self.config.post_receive_callback:
                try:
                    await self.config.post_receive_callback(info)
                except Exception:
                    logger.exception("TUS post-receive hook failed for %s", info.id)

            resp_headers: dict[str, str] = {"Upload-Offset": str(info.offset)}
            exp = _expiration_header(self.config)
            if exp:
                resp_headers["Upload-Expires"] = exp

            resp = TusResponse(status_code=204, headers=_tus_headers(resp_headers))

            if self._is_complete(info):
                await upload.finish_upload()
                await self._fire_finish(info)

            return resp
        finally:
            if lock:
                await lock.unlock()

    # ── GET (download) ───────────────────────────────────────────────────────

    async def get_file(self, request: TusRequest) -> TusResponse:
        # P0: skip version check for GET (browsers may visit)
        if self.config.disable_download:
            return TusResponse(status_code=405)

        upload_id = _extract_id(request.path, self.config.base_path)
        upload = await self.store.get_upload(upload_id)
        info = await upload.get_info()

        content_type = info.metadata.get("filetype", info.metadata.get("type", "application/octet-stream"))
        filename = _sanitize_filename(info.metadata.get("filename", upload_id))

        disposition = "inline" if content_type in _SAFE_CONTENT_TYPES else "attachment"

        # P1: stream response instead of loading entire file into memory
        reader = await upload.get_reader()

        async def file_stream():
            try:
                while True:
                    chunk = reader.read(65536)
                    if not chunk:
                        break
                    yield chunk
            finally:
                reader.close()

        return TusResponse(
            status_code=200,
            body_stream=file_stream(),
            headers={
                "Content-Type": content_type,
                "Content-Disposition": f'{disposition}; filename="{filename}"',
                "Content-Length": str(info.offset),
            },
        )

    # ── DELETE (termination) ─────────────────────────────────────────────────

    async def delete_file(self, request: TusRequest) -> TusResponse:
        self._check_tus_version(request)
        if not self.supports_terminate:
            return TusResponse(status_code=405)

        upload_id = _extract_id(request.path, self.config.base_path)

        lock = None
        if self.locker:
            lock = self.locker.new_lock(upload_id)
            await lock.lock(lambda: None)

        try:
            upload = await self.store.get_upload(upload_id)
            info = await upload.get_info()
            if isinstance(upload, TerminatableUpload):
                await upload.terminate()
            if self.config.post_terminate_callback:
                await self.config.post_terminate_callback(info)
        finally:
            if lock:
                await lock.unlock()

        return TusResponse(status_code=204, headers=_tus_headers())

    # ── Internal helpers ─────────────────────────────────────────────────────

    def _check_tus_version(self, request: TusRequest) -> None:
        v = request.header("tus-resumable")
        if v and v != TUS_VERSION:
            raise ErrUnsupportedVersion()

    def _is_complete(self, info: FileInfo) -> bool:
        return not info.size_is_deferred and not info.is_partial and info.offset >= info.size

    async def _write_chunk(self, request: TusRequest, upload: Any, info: FileInfo) -> int:
        max_bytes = info.size - info.offset if not info.size_is_deferred else (
            self.config.max_size - info.offset if self.config.max_size > 0 else 2**40
        )
        if max_bytes <= 0 or request.body_stream is None:
            return 0

        reader = BodyReader(request.body_stream, max_bytes=max_bytes,
                            network_timeout=self.config.network_timeout)
        written = await upload.write_chunk(info.offset, reader)

        if reader.has_error:
            logger.warning("TUS body read error for %s: %s", info.id, reader.error)

        return written

    async def _concat(self, final_upload: Any, final_info: FileInfo, partial_ids: list[str]) -> None:
        partials: list[Upload] = []
        for pid in partial_ids:
            p_upload = await self.store.get_upload(pid)
            p_info = await p_upload.get_info()
            if p_info.offset != p_info.size:
                raise ErrUploadNotFinished()
            partials.append(p_upload)

        if isinstance(final_upload, ConcatableUpload):
            await final_upload.concat_uploads(partials)

    async def _fire_finish(self, info: FileInfo) -> None:
        if self.config.post_finish_callback:
            try:
                await self.config.post_finish_callback(info)
            except Exception:
                logger.exception("TUS post-finish hook failed for %s", info.id)
