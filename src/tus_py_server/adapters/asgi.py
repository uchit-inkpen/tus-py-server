"""ASGI adapter — mount TusHandler as a raw ASGI app.

Works with any ASGI framework (Starlette, FastAPI, Litestar, etc.).

Usage:
    app.mount("/files/tus", TusAsgiApp(handler))
"""

from __future__ import annotations

from typing import Any

from tus_py_server.handler import TusHandler
from tus_py_server.http import TusRequest


class TusAsgiApp:
    """ASGI3 application that delegates to a TusHandler."""

    def __init__(self, handler: TusHandler):
        self.handler = handler

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return

        method = scope["method"]
        path = scope.get("path", "/")
        raw_headers = {k.decode(): v.decode() for k, v in scope.get("headers", [])}

        async def body_stream():
            while True:
                msg = await receive()
                body = msg.get("body", b"")
                if body:
                    yield body
                if not msg.get("more_body", False):
                    break

        request = TusRequest(
            method=method,
            path=path,
            _raw_headers=raw_headers,
            body_stream=body_stream(),
        )

        response = await self.handler.handle(request)

        await send({
            "type": "http.response.start",
            "status": response.status_code,
            "headers": [(k.encode(), v.encode()) for k, v in response.headers.items()],
        })

        # Support streaming responses (for GET on large files)
        if response.body_stream is not None:
            async for chunk in response.body_stream:
                await send({
                    "type": "http.response.body",
                    "body": chunk,
                    "more_body": True,
                })
            await send({"type": "http.response.body", "body": b"", "more_body": False})
        else:
            await send({
                "type": "http.response.body",
                "body": response.body,
            })
