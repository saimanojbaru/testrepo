"""FastAPI server for desktop use: serves the web UI and forwards API calls to the Controller.

Bind it to localhost. It has no login because it is a single-user tool; instead, state-changing
requests must be JSON from the page itself, so another website open in the same browser cannot
change settings behind your back (CSRF), and the Host header must be local (DNS rebinding).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .config import ScannerConfig
from .controller import ApiError, Controller
from .feeds.base import Feed
from .runtime import Hub, Runtime
from .settings import SettingsStore

__all__ = ["Hub", "Runtime", "create_app"]

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).parent / "web"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]", "testserver"}


def _host_name(value: str) -> str:
    if value.startswith("["):
        return value.split("]", 1)[0] + "]"
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if origin is None:
        return True  # non-browser clients (curl, tests) send no Origin
    return origin.split("://", 1)[-1] == request.headers.get("host", "")


def create_app(
    feed_factory: Callable[[], Feed] | None = None,
    cfg: ScannerConfig | None = None,
    alert_score: int | None = None,
    store: SettingsStore | None = None,
    extra_hosts: set[str] | None = None,
    news_mode: str = "off",
) -> FastAPI:
    """With ``feed_factory`` the feed is fixed (sim/replay); otherwise it follows saved settings."""
    controller = Controller(store=store, feed_factory=feed_factory, cfg=cfg, alert_score=alert_score,
                            news_mode=news_mode)
    allowed_hosts = LOCAL_HOSTS | (extra_hosts or set())

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await controller.start()
        try:
            yield
        finally:
            await controller.stop()

    app = FastAPI(title="obscan", lifespan=lifespan)
    app.state.controller = controller
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if _host_name(request.headers.get("host", "")) not in allowed_hosts:
            return JSONResponse({"detail": "host not allowed"}, status_code=403)
        if request.method == "POST":
            json_body = request.headers.get("content-type", "").startswith("application/json")
            if not json_body or not _same_origin(request):
                return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        return await call_next(request)

    async def answer(method: str, request: Request, body: dict[str, Any] | None = None) -> JSONResponse:
        path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        try:
            return JSONResponse(await controller.dispatch(method, path, body))
        except ApiError as exc:
            return JSONResponse({"detail": exc.message}, status_code=exc.status)

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/api/chain/files/{name}", response_model=None)
    async def chain_file(name: str) -> Response:
        """A day of the option-chain recorder, as a download (the phone shares it through the share sheet)."""
        path = controller.chain.path(name)
        if path is None:
            return JSONResponse({"detail": "no such file"}, status_code=404)
        return FileResponse(path, media_type="text/csv", filename=name)

    @app.get("/api/news/files/{name}", response_model=None)
    async def news_file(name: str) -> Response:
        """The Events tab's latest export of saved news, as a download (the phone shares it through the share sheet)."""
        path = controller.news_export_file(name)
        if path is None:
            return JSONResponse({"detail": "no such file"}, status_code=404)
        return FileResponse(path, media_type="text/csv", filename=name)

    @app.get("/api/{rest:path}")
    async def api_get(request: Request) -> JSONResponse:
        return await answer("GET", request)

    @app.post("/api/{rest:path}")
    async def api_post(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse({"detail": "body must be JSON"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"detail": "body must be a JSON object"}, status_code=400)
        return await answer("POST", request, body)

    @app.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        if _host_name(socket.headers.get("host", "")) not in allowed_hosts:
            await socket.close(code=1008)
            return
        await socket.accept()
        queue = controller.hub.register()

        async def sender() -> None:
            while True:
                await socket.send_text(await queue.get())

        send_task = asyncio.create_task(sender())
        try:
            await socket.send_text(json.dumps(controller.hello()))
            await socket.send_text(json.dumps(controller.runtime.pulse_message(with_paths=True)))
            while True:
                await socket.receive_text()  # we only listen to notice disconnects
        except WebSocketDisconnect:
            pass
        finally:
            controller.hub.unregister(queue)
            send_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await send_task

    return app
