"""Framework-agnostic HTTP abstractions for the TUS handler."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import AsyncIterator


@dataclass
class TusRequest:
    """Minimal HTTP request abstraction. Framework adapters convert to this."""
    method: str
    path: str
    _raw_headers: dict[str, str] = field(default_factory=dict, repr=False)
    body_stream: AsyncIterator[bytes] | None = None
    # Normalized lowercase header map — built on init
    headers: dict[str, str] = field(default_factory=dict, init=False)

    def __post_init__(self):
        self.headers = {k.lower(): v for k, v in self._raw_headers.items()}

    def header(self, name: str, default: str = "") -> str:
        return self.headers.get(name.lower(), default)


@dataclass
class TusResponse:
    """Minimal HTTP response. Framework adapters convert from this."""
    status_code: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    # For streaming large responses (GET). If set, adapters should stream this
    # instead of body.
    body_stream: AsyncIterator[bytes] | None = None
