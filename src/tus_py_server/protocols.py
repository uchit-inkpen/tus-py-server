"""TUS protocol types — port of tusd/pkg/handler/datastore.go."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import IO, AsyncIterator, Callable


@dataclass
class FileInfo:
    id: str = ""
    size: int = 0
    size_is_deferred: bool = False
    offset: int = 0
    metadata: dict[str, str] = field(default_factory=dict)
    is_partial: bool = False
    is_final: bool = False
    partial_uploads: list[str] = field(default_factory=list)
    storage: dict[str, str] = field(default_factory=dict)


@dataclass
class FileInfoChanges:
    id: str = ""
    metadata: dict[str, str] | None = None
    storage: dict[str, str] | None = None


class Upload(ABC):
    @abstractmethod
    async def write_chunk(self, offset: int, src: AsyncIterator[bytes]) -> int: ...

    @abstractmethod
    async def get_info(self) -> FileInfo: ...

    @abstractmethod
    async def get_reader(self) -> IO[bytes]: ...

    @abstractmethod
    async def finish_upload(self) -> None: ...


class DataStore(ABC):
    @abstractmethod
    async def new_upload(self, info: FileInfo) -> Upload: ...

    @abstractmethod
    async def get_upload(self, upload_id: str) -> Upload: ...


class TerminatableUpload(ABC):
    @abstractmethod
    async def terminate(self) -> None: ...


class ConcatableUpload(ABC):
    @abstractmethod
    async def concat_uploads(self, partials: list[Upload]) -> None: ...


class LengthDeclarableUpload(ABC):
    @abstractmethod
    async def declare_length(self, length: int) -> None: ...


class Lock(ABC):
    @abstractmethod
    async def lock(self, request_release: Callable[[], None]) -> None: ...

    @abstractmethod
    async def unlock(self) -> None: ...


class Locker(ABC):
    @abstractmethod
    def new_lock(self, upload_id: str) -> Lock: ...
