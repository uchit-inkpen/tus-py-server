"""File-based upload locking — port of tusd/pkg/filelocker/filelocker.go.

Uses {id}.lock files. A .stop file signals the holder to release.
"""

from __future__ import annotations

import asyncio
import os
import time

from tus_py_server.errors import ErrLockTimeout, ErrNotFound
from tus_py_server.protocols import Lock, Locker


class FileLocker(Locker):
    def __init__(self, path: str, holder_poll: float = 5.0, acquirer_poll: float = 2.0,
                 acquire_timeout: float = 20.0):
        self.path = path
        self.holder_poll = holder_poll
        self.acquirer_poll = acquirer_poll
        self.acquire_timeout = acquire_timeout
        os.makedirs(path, exist_ok=True)

    def new_lock(self, upload_id: str) -> FileLock:
        return FileLock(
            lock_path=os.path.join(self.path, upload_id + ".lock"),
            stop_path=os.path.join(self.path, upload_id + ".stop"),
            holder_poll=self.holder_poll,
            acquirer_poll=self.acquirer_poll,
            acquire_timeout=self.acquire_timeout,
        )


class FileLock(Lock):
    def __init__(self, lock_path: str, stop_path: str, holder_poll: float,
                 acquirer_poll: float, acquire_timeout: float):
        self.lock_path = lock_path
        self.stop_path = stop_path
        self.holder_poll = holder_poll
        self.acquirer_poll = acquirer_poll
        self.acquire_timeout = acquire_timeout
        self._poll_task: asyncio.Task | None = None

    async def lock(self, request_release: callable) -> None:
        deadline = time.monotonic() + self.acquire_timeout
        while True:
            try:
                # Use to_thread to avoid blocking the event loop
                await asyncio.to_thread(self._try_acquire)
                break  # acquired
            except FileExistsError:
                try:
                    await asyncio.to_thread(self._touch_stop)
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise ErrLockTimeout()
                await asyncio.sleep(self.acquirer_poll)
            except FileNotFoundError:
                raise ErrNotFound()

        self._poll_task = asyncio.create_task(self._poll_stop(request_release))

    async def unlock(self) -> None:
        if self._poll_task:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
            self._poll_task = None

        await asyncio.to_thread(self._cleanup)

    def _try_acquire(self) -> None:
        fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)

    def _touch_stop(self) -> None:
        open(self.stop_path, "w").close()

    def _cleanup(self) -> None:
        for p in (self.lock_path, self.stop_path):
            try:
                os.remove(p)
            except FileNotFoundError:
                pass

    async def _poll_stop(self, request_release: callable) -> None:
        try:
            while True:
                await asyncio.sleep(self.holder_poll)
                exists = await asyncio.to_thread(os.path.exists, self.stop_path)
                if exists:
                    request_release()
                    return
        except asyncio.CancelledError:
            pass
