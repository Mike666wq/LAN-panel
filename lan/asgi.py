"""容器中的同源 HTTP 入口。"""

from functools import partial
from http import HTTPStatus
import os
from typing import Literal
from urllib.parse import quote

from fastapi import FastAPI, Request
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, StreamingResponse

from .server import TYPES, WEB, overview_data, public_file


class Overview(BaseModel):
    mode: Literal["live", "demo"]
    scenario: Literal["dns", "normal", "remote", "stale"] | None
    updatedAt: str
    devices: list[dict]
    links: list[dict]
    paths: list[dict]
    events: list[dict]


class NoStoreJSON(JSONResponse):
    media_type = TYPES[".json"]

    def __init__(self, content, status_code=200, headers=None):
        super().__init__(content, status_code, {
            **(headers or {}),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        })


class PublicFileResponse(StreamingResponse):
    def __init__(self, stream, content_type):
        self.stream = stream
        headers = {
            "Content-Length": str(os.fstat(stream.fileno()).st_size),
            "X-Content-Type-Options": "nosniff",
        }
        if content_type == TYPES[".json"]:
            headers.update({"Cache-Control": "no-store"})
        super().__init__(iter(partial(stream.read, 64 * 1024), b""),
                         media_type=content_type, headers=headers)

    async def __call__(self, scope, receive, send):
        with self.stream:
            await super().__call__(scope, receive, send)


def create_app(*, web=WEB, demo=None):
    demo_enabled = os.environ.get("LAN_DEMO") == "1" if demo is None else demo
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False)

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        headers = {"Allow": "GET"} if exc.status_code == 405 else exc.headers
        return NoStoreJSON({"error": HTTPStatus(exc.status_code).phrase},
                           status_code=exc.status_code, headers=headers)

    @app.get("/{path:path}")
    def dispatch(request: Request):
        if request.method != "GET":
            raise HTTPException(status_code=405)
        # Uvicorn 已解码 scope['path']。由共享校验器对原始路径解码一次。
        raw_path = request.scope.get("raw_path")
        try:
            raw = raw_path.decode("utf-8") if raw_path is not None else quote(request.scope["path"])
        except UnicodeDecodeError:
            raise HTTPException(status_code=400) from None
        if raw == "/healthz":
            return NoStoreJSON({"status": "ok"})
        if raw == "/api/overview":
            query = request.scope["query_string"].decode("latin-1")
            status, data = overview_data(query, demo_enabled=demo_enabled)
            if status == 200:
                data = Overview.model_validate(data).model_dump()
            return NoStoreJSON(data, status_code=status)
        status, content_type, stream = public_file(web, raw)
        if stream is None:
            raise HTTPException(status_code=status)
        return PublicFileResponse(stream, content_type)

    return app


app = create_app()
