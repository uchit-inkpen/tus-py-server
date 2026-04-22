"""TUS handler configuration — port of tusd/pkg/handler/config.go."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from tus_py_server.protocols import FileInfo, FileInfoChanges


@dataclass
class CorsConfig:
    """CORS configuration matching tusd's CorsConfig."""
    disable: bool = False
    allow_origin: re.Pattern = field(default_factory=lambda: re.compile(".*"))
    allow_methods: str = "POST, HEAD, PATCH, OPTIONS, GET, DELETE"
    allow_headers: str = (
        "Authorization, Origin, X-Requested-With, X-Request-ID, "
        "X-HTTP-Method-Override, Content-Type, Upload-Length, Upload-Offset, "
        "Tus-Resumable, Upload-Metadata, Upload-Defer-Length, Upload-Concat, "
        "Upload-Checksum"
    )
    expose_headers: str = (
        "Upload-Offset, Location, Upload-Length, Tus-Version, Tus-Resumable, "
        "Tus-Max-Size, Tus-Extension, Upload-Metadata, Upload-Defer-Length, "
        "Upload-Concat, Upload-Expires"
    )
    max_age: str = "86400"
    allow_credentials: bool = False


@dataclass
class TusConfig:
    max_size: int = 0  # 0 = unlimited
    base_path: str = "/files/"
    disable_download: bool = False
    disable_termination: bool = False
    cors: CorsConfig = field(default_factory=CorsConfig)
    creation_with_upload: bool = True
    network_timeout: float = 60
    graceful_completion_timeout: int = 10
    acquire_lock_timeout: int = 20
    # Expiration: seconds after which unfinished uploads expire (0 = never)
    expiration: int = 0
    # Hooks — async callables
    pre_create_callback: Callable[[FileInfo], Awaitable[FileInfoChanges | None]] | None = None
    post_finish_callback: Callable[[FileInfo], Awaitable[Any]] | None = None
    post_terminate_callback: Callable[[FileInfo], Awaitable[Any]] | None = None
    post_receive_callback: Callable[[FileInfo], Awaitable[Any]] | None = None
