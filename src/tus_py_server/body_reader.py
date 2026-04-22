"""Async body reader with timeout and error capture — port of tusd body_reader.go.

Wraps an async byte stream. Captures read errors without propagating
to the store (store sees clean EOF). Tracks bytes read.
"""

from __future__ import annotations

import asyncio
from typing import AsyncIterator


class BodyReader:
    """Yields chunks from a body stream with byte limit and optional timeout."""

    def __init__(self, stream: AsyncIterator[bytes], max_bytes: int, network_timeout: float = 0):
        self._stream = stream
        self._max_bytes = max_bytes
        self._timeout = network_timeout if network_timeout > 0 else None
        self._bytes_read = 0
        self._error: Exception | None = None

    @property
    def bytes_read(self) -> int:
        return self._bytes_read

    @property
    def has_error(self) -> bool:
        return self._error is not None

    @property
    def error(self) -> Exception | None:
        return self._error

    async def __aiter__(self) -> AsyncIterator[bytes]:
        remaining = self._max_bytes
        try:
            aiter = self._stream.__aiter__()
            while remaining > 0:
                try:
                    if self._timeout:
                        chunk = await asyncio.wait_for(aiter.__anext__(), timeout=self._timeout)
                    else:
                        chunk = await aiter.__anext__()
                except StopAsyncIteration:
                    break
                if not chunk:
                    continue
                if len(chunk) > remaining:
                    chunk = chunk[:remaining]
                try:
                    yield chunk
                except GeneratorExit:
                    return
                self._bytes_read += len(chunk)
                remaining -= len(chunk)
        except asyncio.TimeoutError:
            self._error = TimeoutError("network read timeout")
        except Exception as e:
            self._error = e
