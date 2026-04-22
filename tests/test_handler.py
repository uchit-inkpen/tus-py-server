"""Tests for tus-py-server core handler and file store."""

from __future__ import annotations

import base64
import tempfile

import pytest

from tus_py_server import FileStore, TusConfig, TusHandler, FileInfo, TusError
from tus_py_server.http import TusRequest, TusResponse
from tus_py_server.stores.locker import FileLocker


@pytest.fixture
def tmp_dir():
    with tempfile.TemporaryDirectory() as d:
        yield d


@pytest.fixture
def handler(tmp_dir):
    store = FileStore(tmp_dir)
    config = TusConfig(base_path="/files/", max_size=10 * 1024 * 1024)
    return TusHandler(store=store, config=config)


@pytest.fixture
def handler_with_locker(tmp_dir):
    store = FileStore(tmp_dir)
    locker = FileLocker(tmp_dir)
    config = TusConfig(base_path="/files/", max_size=10 * 1024 * 1024)
    return TusHandler(store=store, config=config, locker=locker)


def _req(method, path="/files/", headers=None, body=None):
    h = {"tus-resumable": "1.0.0"}
    if headers:
        h.update(headers)

    async def stream():
        if body:
            yield body

    return TusRequest(method=method, path=path, _raw_headers=h,
                      body_stream=stream() if body is not None else None)


def _loc(resp):
    return resp.headers.get("Location", "")


async def _read_body(resp):
    """Read body from either body or body_stream."""
    if resp.body_stream is not None:
        chunks = []
        async for chunk in resp.body_stream:
            chunks.append(chunk)
        return b"".join(chunks)
    return resp.body


# ── OPTIONS ──────────────────────────────────────────────────────────────────

class TestOptions:
    async def test_returns_extensions(self, handler):
        resp = await handler.handle(_req("OPTIONS"))
        assert resp.status_code == 204
        assert "creation" in resp.headers["Tus-Extension"]
        assert resp.headers["Tus-Resumable"] == "1.0.0"

    async def test_returns_max_size(self, handler):
        resp = await handler.handle(_req("OPTIONS"))
        assert resp.headers["Tus-Max-Size"] == str(10 * 1024 * 1024)


# ── POST (creation) ─────────────────────────────────────────────────────────

class TestPost:
    async def test_create_upload(self, handler):
        resp = await handler.handle(_req("POST", headers={"upload-length": "100"}))
        assert resp.status_code == 201
        assert _loc(resp).startswith("/files/")

    async def test_create_with_metadata(self, handler):
        fname = base64.b64encode(b"test.txt").decode()
        resp = await handler.handle(_req("POST", headers={
            "upload-length": "100",
            "upload-metadata": f"filename {fname}",
        }))
        assert resp.status_code == 201

    async def test_create_missing_length(self, handler):
        resp = await handler.handle(_req("POST"))
        assert resp.status_code == 400

    async def test_create_exceeds_max_size(self, handler):
        resp = await handler.handle(_req("POST", headers={"upload-length": "999999999999"}))
        assert resp.status_code == 413

    async def test_create_with_upload(self, handler):
        data = b"hello world"
        resp = await handler.handle(_req("POST", headers={
            "upload-length": str(len(data)),
            "content-type": "application/offset+octet-stream",
        }, body=data))
        assert resp.status_code == 201
        assert resp.headers.get("Upload-Offset") == str(len(data))

    async def test_create_deferred_length(self, handler):
        resp = await handler.handle(_req("POST", headers={"upload-defer-length": "1"}))
        assert resp.status_code == 201

    async def test_length_and_defer_together_rejected(self, handler):
        """P0: Upload-Length + Upload-Defer-Length → 400."""
        resp = await handler.handle(_req("POST", headers={
            "upload-length": "10",
            "upload-defer-length": "1",
        }))
        assert resp.status_code == 400


# ── HEAD (offset query) ─────────────────────────────────────────────────────

class TestHead:
    async def test_head_returns_offset(self, handler):
        create = await handler.handle(_req("POST", headers={"upload-length": "100"}))
        loc = _loc(create)
        resp = await handler.handle(_req("HEAD", path=loc))
        assert resp.status_code == 200
        assert resp.headers["Upload-Offset"] == "0"
        assert resp.headers["Upload-Length"] == "100"

    async def test_head_not_found(self, handler):
        resp = await handler.handle(_req("HEAD", path="/files/nonexistent"))
        assert resp.status_code == 404

    async def test_head_without_tus_resumable(self, handler):
        """P0: HEAD works without Tus-Resumable (browser visit)."""
        create = await handler.handle(_req("POST", headers={"upload-length": "100"}))
        loc = _loc(create)
        resp = await handler.handle(TusRequest(method="HEAD", path=loc, _raw_headers={}))
        assert resp.status_code == 200

    async def test_head_has_content_length(self, handler):
        """P2: Content-Length on HEAD response."""
        create = await handler.handle(_req("POST", headers={"upload-length": "44"}))
        loc = _loc(create)
        resp = await handler.handle(_req("HEAD", path=loc))
        assert resp.headers["Content-Length"] == "44"

    async def test_head_has_nosniff(self, handler):
        """P1: X-Content-Type-Options: nosniff."""
        create = await handler.handle(_req("POST", headers={"upload-length": "10"}))
        loc = _loc(create)
        resp = await handler.handle(_req("HEAD", path=loc))
        assert resp.headers["X-Content-Type-Options"] == "nosniff"


# ── PATCH (upload chunk) ────────────────────────────────────────────────────

class TestPatch:
    async def test_upload_chunk(self, handler):
        create = await handler.handle(_req("POST", headers={"upload-length": "11"}))
        loc = _loc(create)
        resp = await handler.handle(_req("PATCH", path=loc, headers={
            "content-type": "application/offset+octet-stream",
            "upload-offset": "0",
        }, body=b"hello world"))
        assert resp.status_code == 204
        assert resp.headers["Upload-Offset"] == "11"

    async def test_upload_multi_chunk(self, handler):
        create = await handler.handle(_req("POST", headers={"upload-length": "10"}))
        loc = _loc(create)
        r1 = await handler.handle(_req("PATCH", path=loc, headers={
            "content-type": "application/offset+octet-stream",
            "upload-offset": "0",
        }, body=b"hello"))
        assert r1.headers["Upload-Offset"] == "5"
        r2 = await handler.handle(_req("PATCH", path=loc, headers={
            "content-type": "application/offset+octet-stream",
            "upload-offset": "5",
        }, body=b"world"))
        assert r2.headers["Upload-Offset"] == "10"

    async def test_patch_wrong_offset(self, handler):
        create = await handler.handle(_req("POST", headers={"upload-length": "100"}))
        loc = _loc(create)
        resp = await handler.handle(_req("PATCH", path=loc, headers={
            "content-type": "application/offset+octet-stream",
            "upload-offset": "50",
        }, body=b"data"))
        assert resp.status_code == 409

    async def test_patch_wrong_content_type(self, handler):
        create = await handler.handle(_req("POST", headers={"upload-length": "100"}))
        loc = _loc(create)
        resp = await handler.handle(_req("PATCH", path=loc, headers={
            "content-type": "application/json",
            "upload-offset": "0",
        }, body=b"data"))
        assert resp.status_code == 415  # Changed from 400

    async def test_patch_with_locker(self, handler_with_locker):
        create = await handler_with_locker.handle(_req("POST", headers={"upload-length": "5"}))
        loc = _loc(create)
        resp = await handler_with_locker.handle(_req("PATCH", path=loc, headers={
            "content-type": "application/offset+octet-stream",
            "upload-offset": "0",
        }, body=b"hello"))
        assert resp.status_code == 204

    async def test_method_override(self, handler):
        """P0: X-HTTP-Method-Override: PATCH on a POST request."""
        create = await handler.handle(_req("POST", headers={"upload-length": "5"}))
        loc = _loc(create)
        resp = await handler.handle(_req("POST", path=loc, headers={
            "x-http-method-override": "PATCH",
            "content-type": "application/offset+octet-stream",
            "upload-offset": "0",
        }, body=b"hello"))
        assert resp.status_code == 204
        assert resp.headers["Upload-Offset"] == "5"


# ── GET (download) ──────────────────────────────────────────────────────────

class TestGet:
    async def test_download_completed(self, handler):
        data = b"file content here"
        create = await handler.handle(_req("POST", headers={
            "upload-length": str(len(data)),
            "content-type": "application/offset+octet-stream",
        }, body=data))
        loc = _loc(create)
        resp = await handler.handle(_req("GET", path=loc))
        assert resp.status_code == 200
        body = await _read_body(resp)
        assert body == data

    async def test_download_disabled(self, tmp_dir):
        store = FileStore(tmp_dir)
        config = TusConfig(base_path="/files/", disable_download=True)
        h = TusHandler(store=store, config=config)
        create = await h.handle(_req("POST", headers={
            "upload-length": "5",
            "content-type": "application/offset+octet-stream",
        }, body=b"hello"))
        loc = _loc(create)
        resp = await h.handle(_req("GET", path=loc))
        assert resp.status_code == 405

    async def test_get_without_tus_resumable(self, handler):
        """P0: GET works without Tus-Resumable (browser visit)."""
        data = b"hello"
        create = await handler.handle(_req("POST", headers={
            "upload-length": str(len(data)),
            "content-type": "application/offset+octet-stream",
        }, body=data))
        loc = _loc(create)
        resp = await handler.handle(TusRequest(method="GET", path=loc, _raw_headers={}))
        assert resp.status_code == 200


# ── DELETE (termination) ────────────────────────────────────────────────────

class TestDelete:
    async def test_delete_upload(self, handler, tmp_dir):
        create = await handler.handle(_req("POST", headers={
            "upload-length": "5",
            "content-type": "application/offset+octet-stream",
        }, body=b"hello"))
        loc = _loc(create)
        resp = await handler.handle(_req("DELETE", path=loc))
        assert resp.status_code == 204
        head = await handler.handle(_req("HEAD", path=loc))
        assert head.status_code == 404


# ── Hooks ────────────────────────────────────────────────────────────────────

class TestHooks:
    async def test_post_finish_callback(self, tmp_dir):
        finished = []
        async def on_finish(info):
            finished.append(info.id)
        store = FileStore(tmp_dir)
        config = TusConfig(base_path="/files/", post_finish_callback=on_finish)
        h = TusHandler(store=store, config=config)
        data = b"done"
        await h.handle(_req("POST", headers={
            "upload-length": str(len(data)),
            "content-type": "application/offset+octet-stream",
        }, body=data))
        assert len(finished) == 1

    async def test_pre_create_callback(self, tmp_dir):
        from tus_py_server import FileInfoChanges
        async def before_create(info):
            return FileInfoChanges(id="custom-id-123")
        store = FileStore(tmp_dir)
        config = TusConfig(base_path="/files/", pre_create_callback=before_create)
        h = TusHandler(store=store, config=config)
        create = await h.handle(_req("POST", headers={"upload-length": "10"}))
        assert "custom-id-123" in _loc(create)

    async def test_post_receive_callback(self, tmp_dir):
        """P2: post_receive fires on PATCH."""
        received = []
        async def on_receive(info):
            received.append(info.id)
        store = FileStore(tmp_dir)
        config = TusConfig(base_path="/files/", post_receive_callback=on_receive)
        h = TusHandler(store=store, config=config)
        create = await h.handle(_req("POST", headers={"upload-length": "5"}))
        loc = _loc(create)
        await h.handle(_req("PATCH", path=loc, headers={
            "content-type": "application/offset+octet-stream",
            "upload-offset": "0",
        }, body=b"hello"))
        assert len(received) == 1


# ── FileStore ────────────────────────────────────────────────────────────────

class TestFileStore:
    async def test_new_and_get(self, tmp_dir):
        store = FileStore(tmp_dir)
        info = FileInfo(size=100, metadata={"filename": "test.txt"})
        upload = await store.new_upload(info)
        created = await upload.get_info()
        assert created.id
        assert created.size == 100
        retrieved = await store.get_upload(created.id)
        ri = await retrieved.get_info()
        assert ri.id == created.id

    async def test_write_and_read(self, tmp_dir):
        store = FileStore(tmp_dir)
        info = FileInfo(size=5)
        upload = await store.new_upload(info)
        async def chunks():
            yield b"hello"
        await upload.write_chunk(0, chunks())
        updated = await upload.get_info()
        assert updated.offset == 5
        reader = await upload.get_reader()
        assert reader.read() == b"hello"
        reader.close()

    async def test_crash_recovery_offset(self, tmp_dir):
        store = FileStore(tmp_dir)
        info = FileInfo(size=10)
        upload = await store.new_upload(info)
        uid = (await upload.get_info()).id
        async def chunks():
            yield b"12345"
        await upload.write_chunk(0, chunks())
        upload2 = await store.get_upload(uid)
        info2 = await upload2.get_info()
        assert info2.offset == 5

    async def test_not_found(self, tmp_dir):
        store = FileStore(tmp_dir)
        with pytest.raises(TusError) as exc_info:
            await store.get_upload("nonexistent")
        assert exc_info.value.status_code == 404


# ── Version check ────────────────────────────────────────────────────────────

class TestVersionCheck:
    async def test_wrong_version_rejected(self, handler):
        resp = await handler.handle(_req("POST", headers={
            "tus-resumable": "0.2.2",
            "upload-length": "100",
        }))
        assert resp.status_code == 412

    async def test_unsupported_method(self, handler):
        resp = await handler.handle(TusRequest(method="PUT", path="/files/", _raw_headers={}))
        assert resp.status_code == 405


# ── CORS ─────────────────────────────────────────────────────────────────────

class TestCORS:
    async def test_cors_preflight(self, handler):
        resp = await handler.handle(_req("OPTIONS", headers={"origin": "https://example.com"}))
        assert resp.headers["Access-Control-Allow-Origin"] == "https://example.com"
        assert "POST" in resp.headers["Access-Control-Allow-Methods"]

    async def test_cors_actual_request(self, handler):
        resp = await handler.handle(_req("POST", headers={
            "origin": "https://example.com",
            "upload-length": "10",
        }))
        assert resp.headers["Access-Control-Allow-Origin"] == "https://example.com"
        assert "Upload-Offset" in resp.headers.get("Access-Control-Expose-Headers", "")
