"""容器中的同源 HTTP 入口。"""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial
from http import HTTPStatus
import json
import os
import time
from typing import Literal
from urllib.parse import quote

from fastapi import FastAPI, Request
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, StreamingResponse

from .api import APIDispatcher
from .auth import RuntimeConfig
from .schema import APIError, MAX_BODY_BYTES
from .server import SCRIPTS_DIR, TYPES, WEB, public_file, public_script

SSE_POLL_INTERVAL_SECONDS = 2.0
SSE_KEEPALIVE_INTERVAL_SECONDS = 15.0


class Capabilities(BaseModel):
    inventoryWrite: bool
    reportImport: bool
    sshCollect: bool = False


class Overview(BaseModel):
    mode: Literal["live", "demo"]
    scenario: Literal["dns", "normal", "remote", "stale"] | None
    updatedAt: str
    capabilities: Capabilities
    discoverySummary: dict | None = None
    networkSummary: dict | None = None
    networkPaths: list[dict] = []
    gateway: dict | None = None
    probes: dict | None = None
    diagnostics: dict | None = None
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


def _decode_raw_path(request: Request) -> str:
    # Uvicorn 已解码 scope['path']。由共享校验器对原始路径解码一次。
    raw_path = request.scope.get("raw_path")
    try:
        return raw_path.decode("utf-8") if raw_path is not None else quote(request.scope["path"])
    except UnicodeDecodeError:
        raise HTTPException(status_code=400) from None


def _headers_dict(request: Request) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in request.scope.get("headers", [])}


async def _read_bounded_body(request: Request) -> bytes | None:
    chunks = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(chunks) + len(chunk) > MAX_BODY_BYTES:
            return None
        chunks.extend(chunk)
    return bytes(chunks)


def create_app(*, web=WEB, scripts=SCRIPTS_DIR, demo=None, data_dir=None, admin_token=None, allowed_origins=None,
               discovery_dir=None, discovery_interval=None, ssh_enabled=None,
               ssh_allowed_cidrs=None, ssh_trusted_proxy_https=None,
               gateway_file=None, probes_file=None,
               ssh_service_manager=None):
    config = RuntimeConfig.from_env(
        demo=demo, data_dir=data_dir, admin_token=admin_token, allowed_origins=allowed_origins,
        discovery_dir=discovery_dir, discovery_interval=discovery_interval,
        ssh_enabled=ssh_enabled, ssh_allowed_cidrs=ssh_allowed_cidrs,
        ssh_trusted_proxy_https=ssh_trusted_proxy_https,
        gateway_file=gateway_file, probes_file=probes_file,
    )
    dispatcher = APIDispatcher(config, ssh_service_manager=ssh_service_manager)
    @asynccontextmanager
    async def lifespan(_app):
        task = None
        ssh_poll_task = None
        if (
            dispatcher.store is not None
            and config.discovery_dir is not None
            and config.discovery_interval > 0
        ):
            async def _sync_loop():
                while True:
                    await asyncio.sleep(config.discovery_interval)
                    try:
                        await asyncio.to_thread(dispatcher.store.sync_discovery_dir, config.discovery_dir)
                    except Exception:
                        pass

            task = asyncio.create_task(_sync_loop())
        if (
            dispatcher.store is not None
            and dispatcher.ssh_manager.config.enabled
            and (
                dispatcher.ssh_manager.config.auto_poll_key_file
                or dispatcher.ssh_manager.auto_poll_auth_factory is not None
            )
        ):
            poll_interval = max(1, int(dispatcher.ssh_manager.config.auto_poll_interval_seconds))

            async def _ssh_poll_loop():
                while True:
                    await asyncio.sleep(poll_interval)
                    try:
                        await dispatcher.ssh_manager.auto_poll_once_async(dispatcher.store)
                    except Exception:
                        pass

            ssh_poll_task = asyncio.create_task(_ssh_poll_loop())
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            if ssh_poll_task is not None:
                ssh_poll_task.cancel()
                try:
                    await ssh_poll_task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False, lifespan=lifespan)
    app.state.lan_config = config
    app.state.lan_dispatcher = dispatcher

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        headers = dict(exc.headers or {})
        if exc.status_code == 405:
            try:
                raw = _decode_raw_path(request)
                _, _, allowed = dispatcher.match_api_route(raw)
                headers["Allow"] = ", ".join(allowed) if allowed else "GET"
            except HTTPException:
                headers["Allow"] = "GET"
        return NoStoreJSON({"error": HTTPStatus(exc.status_code).phrase},
                           status_code=exc.status_code, headers=headers)

    async def handle_api(request: Request, raw: str):
        query = request.scope["query_string"].decode("latin-1")
        headers = _headers_dict(request)
        scheme = request.scope.get("scheme", "http")
        body = b""
        if request.method in ("POST", "PUT"):
            bounded = await _read_bounded_body(request)
            if bounded is None:
                return NoStoreJSON(
                    {"error": f"请求体超出大小上限（{MAX_BODY_BYTES} 字节）", "code": "payload_too_large"},
                    status_code=413,
                )
            body = bounded
        status, data, extra_headers = await asyncio.to_thread(
            dispatcher.handle,
            method=request.method,
            raw_path=raw,
            query=query,
            headers=headers,
            body=body,
            scheme=scheme,
            client_ip=request.client.host if request.client else None,
        )
        if status == 200 and raw == "/api/overview":
            data = Overview.model_validate(data).model_dump()
        return NoStoreJSON(data, status_code=status, headers=extra_headers)

    async def handle_events_stream(request: Request):
        if request.method != "GET":
            return NoStoreJSON(
                {"error": HTTPStatus.METHOD_NOT_ALLOWED.phrase},
                status_code=405,
                headers={"Allow": "GET"},
            )
        query = request.scope["query_string"].decode("latin-1")
        headers = _headers_dict(request)
        try:
            max_events = await asyncio.to_thread(
                dispatcher.authorize_events_stream,
                headers=headers,
                query=query,
            )
        except APIError as err:
            return NoStoreJSON(err.to_payload(), status_code=err.status, headers=err.headers)

        async def event_generator():
            events_sent = 0
            last_fp = await asyncio.to_thread(dispatcher.compute_state_fingerprint)
            last_keepalive = time.monotonic()
            now_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            payload = json.dumps({"fingerprint": last_fp, "at": now_iso}, separators=(",", ":"))
            yield f"event: refresh\ndata: {payload}\n\n".encode("utf-8")
            events_sent += 1
            if max_events is not None and events_sent >= max_events:
                return
            try:
                while True:
                    await asyncio.sleep(SSE_POLL_INTERVAL_SECONDS)
                    if await request.is_disconnected():
                        return
                    current_fp = await asyncio.to_thread(dispatcher.compute_state_fingerprint)
                    if current_fp != last_fp:
                        last_fp = current_fp
                        last_keepalive = time.monotonic()
                        now_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")
                        payload = json.dumps({"fingerprint": current_fp, "at": now_iso}, separators=(",", ":"))
                        yield f"event: refresh\ndata: {payload}\n\n".encode("utf-8")
                        events_sent += 1
                        if max_events is not None and events_sent >= max_events:
                            return
                    elif time.monotonic() - last_keepalive >= SSE_KEEPALIVE_INTERVAL_SECONDS:
                        last_keepalive = time.monotonic()
                        yield b": keepalive\n\n"
            except (asyncio.CancelledError, GeneratorExit):
                return

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache, no-store",
                "X-Accel-Buffering": "no",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", "TRACE"])
    async def dispatch(request: Request):
        raw = _decode_raw_path(request)
        if raw == "/healthz":
            if request.method != "GET":
                raise HTTPException(status_code=405)
            return NoStoreJSON({"status": "ok"})
        if raw == "/api/events":
            return await handle_events_stream(request)
        if raw.startswith("/api/"):
            return await handle_api(request, raw)
        if request.method != "GET":
            raise HTTPException(status_code=405)
        if raw.startswith("/scripts/"):
            status, content_type, stream = public_script(scripts, raw)
            if stream is None:
                raise HTTPException(status_code=status)
            return PublicFileResponse(stream, content_type)
        status, content_type, stream = public_file(web, raw)
        if stream is None:
            raise HTTPException(status_code=status)
        return PublicFileResponse(stream, content_type)

    return app


app = create_app()
