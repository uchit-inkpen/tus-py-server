"""FastAPI adapter — creates an APIRouter for TUS endpoints.

Usage:
    from tus_py_server.adapters.fastapi import create_tus_router

    router = create_tus_router(handler)
    app.include_router(router, prefix="/files/tus")
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from starlette.responses import Response as StarletteResponse, StreamingResponse

from tus_py_server.handler import TusHandler
from tus_py_server.http import TusRequest


def _to_tus_request(request: Request) -> TusRequest:
    return TusRequest(
        method=request.method,
        path=request.url.path,
        _raw_headers=dict(request.headers),
        body_stream=request.stream(),
    )


def _to_starlette_response(resp) -> StarletteResponse:
    if resp.body_stream is not None:
        return StreamingResponse(
            content=resp.body_stream,
            status_code=resp.status_code,
            headers=resp.headers,
        )
    return StarletteResponse(
        content=resp.body,
        status_code=resp.status_code,
        headers=resp.headers,
    )


def create_tus_router(handler: TusHandler) -> APIRouter:
    """Create a FastAPI APIRouter wired to the given TusHandler."""
    router = APIRouter()

    @router.api_route("", methods=["OPTIONS"])
    async def tus_options(request: Request):
        return _to_starlette_response(await handler.handle(_to_tus_request(request)))

    @router.api_route("", methods=["POST"])
    async def tus_post(request: Request):
        return _to_starlette_response(await handler.handle(_to_tus_request(request)))

    @router.api_route("/{upload_id:path}", methods=["HEAD"])
    async def tus_head(request: Request, upload_id: str):
        return _to_starlette_response(await handler.handle(_to_tus_request(request)))

    @router.api_route("/{upload_id:path}", methods=["PATCH"])
    async def tus_patch(request: Request, upload_id: str):
        return _to_starlette_response(await handler.handle(_to_tus_request(request)))

    @router.api_route("/{upload_id:path}", methods=["GET"])
    async def tus_get(request: Request, upload_id: str):
        return _to_starlette_response(await handler.handle(_to_tus_request(request)))

    @router.api_route("/{upload_id:path}", methods=["DELETE"])
    async def tus_delete(request: Request, upload_id: str):
        return _to_starlette_response(await handler.handle(_to_tus_request(request)))

    return router
