"""File-based TUS storage — port of tusd/pkg/filestore/filestore.go.

Each upload is stored as two files:
  {id}       — raw binary data
  {id}.info  — JSON metadata (FileInfo)

Offset is always derived from os.stat(bin_path).st_size for crash recovery.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from dataclasses import asdict
from typing import IO, AsyncIterator

from tus_py_server.errors import ErrNotFound
from tus_py_server.protocols import (
    ConcatableUpload,
    DataStore,
    FileInfo,
    LengthDeclarableUpload,
    TerminatableUpload,
    Upload,
)

STORAGE_KEY_PATH = "Path"
STORAGE_KEY_INFO_PATH = "InfoPath"


class FileStore(DataStore):
    def __init__(self, path: str):
        self.path = path
        os.makedirs(path, exist_ok=True)

    async def new_upload(self, info: FileInfo) -> FileUpload:
        if not info.id:
            info.id = uuid.uuid4().hex

        info_path = self._info_path(info.id)
        bin_path = (
            info.storage.get(STORAGE_KEY_PATH)
            if info.storage and info.storage.get(STORAGE_KEY_PATH)
            else self._bin_path(info.id)
        )
        if not os.path.isabs(bin_path):
            bin_path = os.path.join(self.path, bin_path)

        info.storage = {"Type": "filestore", STORAGE_KEY_PATH: bin_path, STORAGE_KEY_INFO_PATH: info_path}

        await asyncio.to_thread(self._create_file, bin_path, b"")
        upload = FileUpload(info=info, bin_path=bin_path, info_path=info_path)
        await upload._write_info()
        return upload

    async def get_upload(self, upload_id: str) -> FileUpload:
        info_path = self._info_path(upload_id)
        try:
            data = await asyncio.to_thread(self._read_file, info_path)
        except FileNotFoundError:
            raise ErrNotFound()
        info = FileInfo(**json.loads(data))

        bin_path = (
            info.storage.get(STORAGE_KEY_PATH)
            if info.storage and info.storage.get(STORAGE_KEY_PATH)
            else self._bin_path(upload_id)
        )

        try:
            stat = await asyncio.to_thread(os.stat, bin_path)
        except FileNotFoundError:
            raise ErrNotFound()
        info.offset = stat.st_size

        return FileUpload(info=info, bin_path=bin_path, info_path=info_path)

    def _bin_path(self, upload_id: str) -> str:
        return os.path.join(self.path, upload_id)

    def _info_path(self, upload_id: str) -> str:
        return os.path.join(self.path, upload_id + ".info")

    @staticmethod
    def _create_file(path: str, content: bytes) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)

    @staticmethod
    def _read_file(path: str) -> bytes:
        with open(path, "rb") as f:
            return f.read()


class FileUpload(Upload, TerminatableUpload, ConcatableUpload, LengthDeclarableUpload):
    def __init__(self, info: FileInfo, bin_path: str, info_path: str):
        self.info = info
        self.bin_path = bin_path
        self.info_path = info_path

    async def get_info(self) -> FileInfo:
        return self.info

    async def write_chunk(self, offset: int, src: AsyncIterator[bytes]) -> int:
        """Stream chunks directly to disk instead of buffering in memory."""
        written = 0

        def _open_file():
            return open(self.bin_path, "ab")

        f = await asyncio.to_thread(_open_file)
        try:
            async for chunk in src:
                await asyncio.to_thread(f.write, chunk)
                written += len(chunk)
        finally:
            await asyncio.to_thread(f.close)

        self.info.offset += written
        return written

    async def get_reader(self) -> IO[bytes]:
        return await asyncio.to_thread(open, self.bin_path, "rb")

    async def finish_upload(self) -> None:
        pass

    async def terminate(self) -> None:
        for p in (self.bin_path, self.info_path):
            try:
                await asyncio.to_thread(os.remove, p)
            except FileNotFoundError:
                pass

    async def concat_uploads(self, partials: list[Upload]) -> None:
        def _concat(paths: list[str]) -> None:
            with open(self.bin_path, "ab") as dst:
                for p in paths:
                    with open(p, "rb") as src:
                        while True:
                            chunk = src.read(65536)
                            if not chunk:
                                break
                            dst.write(chunk)

        paths = []
        for p in partials:
            info = await p.get_info()
            paths.append(info.storage.get(STORAGE_KEY_PATH, ""))
        await asyncio.to_thread(_concat, paths)

    async def declare_length(self, length: int) -> None:
        self.info.size = length
        self.info.size_is_deferred = False
        await self._write_info()

    async def _write_info(self) -> None:
        data = json.dumps(asdict(self.info)).encode()
        await asyncio.to_thread(self._write_file, self.info_path, data)

    @staticmethod
    def _write_file(path: str, data: bytes) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
