"""FastAPI server: runs the feed -> engine loop and streams state to the browser.

Bind it to localhost. It has no authentication because it is a single-user tool.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections import deque
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import ScannerConfig
from .engine import Scanner
from .feeds.base import Feed
from .models import (
    BarClosed,
    Heartbeat,
    LevelEvent,
    StructureBreak,
    SweepEvent,
    Tick,
    ZoneEvent,
)
from .serialize import (
    alert_for,
    bar_dict,
    chart_payload,
    overview_row,
    structure_payload,
)

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).parent / "web"
TICK_PUSH_SEC = 0.25
OVERVIEW_PUSH_SEC = 1.0
CLIENT_QUEUE = 2000
MAX_CHART_BARS = 2000
WARMUP_YIELD_EVERY = 2000


class Hub:
    """Fan-out to WebSocket clients; a slow client loses messages instead of stalling the feed."""

    def __init__(self) -> None:
        self._clients: set[asyncio.Queue[str]] = set()

    def register(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=CLIENT_QUEUE)
        self._clients.add(q)
        return q

    def unregister(self, q: asyncio.Queue[str]) -> None:
        self._clients.discard(q)

    @property
    def size(self) -> int:
        return len(self._clients)

    def broadcast(self, message: dict[str, Any]) -> None:
        if not self._clients:
            return
        text = json.dumps(message, separators=(",", ":"))
        for q in self._clients:
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            q.put_nowait(text)


class Runtime:
    def __init__(self, feed: Feed, cfg: ScannerConfig, alert_score: int) -> None:
        self.feed = feed
        self.scanner = Scanner(feed.symbols, cfg)
        self.alert_score = alert_score
        self.hub = Hub()
        self.alerts: deque[dict[str, Any]] = deque(maxlen=300)
        self.status = "starting"
        self.error: str | None = None
        self._tick_dirty: set[str] = set()
        self._structure_dirty: set[str] = set()
        self._clock_offset = 0.0  # exchange time minus local time, from the latest tick

    async def run(self) -> None:
        try:
            self.status = "warming up"
            history = await self.feed.history()
            for n, bar in enumerate(history, start=1):
                self.scanner.handle(bar)
                if n % WARMUP_YIELD_EVERY == 0:
                    await asyncio.sleep(0)
            self.status = "live"
            clock = asyncio.create_task(self._wall_clock()) if self.feed.needs_wall_clock else None
            try:
                async for event in self.feed.stream():
                    self.process(event)
            finally:
                if clock:
                    clock.cancel()
            self.status = "ended"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # surface feed failures in the UI instead of dying silently
            log.exception("feed loop failed")
            self.status, self.error = "error", f"{type(exc).__name__}: {exc}"

    def process(self, event: Tick | Any) -> None:
        events = self.scanner.handle(event)
        if isinstance(event, Tick):
            self._tick_dirty.add(event.symbol)
            self._clock_offset = event.ts - time.time()
        for ev in events:
            self._route(ev)

    def _route(self, ev: object) -> None:
        if isinstance(ev, BarClosed):
            b = ev.bar
            self._tick_dirty.add(b.symbol)
            if b.tf in self.scanner.cfg.timeframes:
                self.hub.broadcast({"type": "bar", "symbol": b.symbol, "tf": b.tf, "bar": bar_dict(b)})
            return
        symbol = _event_symbol(ev)
        if symbol:
            self._structure_dirty.add(symbol)
        alert = alert_for(ev, self.alert_score)
        if alert:
            self.alerts.append(alert)
            self.hub.broadcast({"type": "alert", "alert": alert})

    async def _wall_clock(self) -> None:
        """Close bars on time for quiet symbols. The clock follows exchange timestamps, so a
        PC clock running fast cannot close a minute early and drop its last ticks."""
        while True:
            await asyncio.sleep(1)
            self.process(Heartbeat(self.exchange_now()))

    def exchange_now(self) -> int:
        return int(time.time() + self._clock_offset)

    async def pump(self) -> None:
        """Throttled pushes: forming candles 4x/second, overview once a second."""
        last_overview = 0.0
        while True:
            await asyncio.sleep(TICK_PUSH_SEC)
            if self.hub.size == 0:
                self._tick_dirty.clear()
                self._structure_dirty.clear()
                continue
            self.flush_dirty()
            now = time.monotonic()
            if now - last_overview >= OVERVIEW_PUSH_SEC:
                last_overview = now
                self.hub.broadcast(self.overview_message())

    def flush_dirty(self) -> None:
        tfs = self.scanner.cfg.timeframes
        if self._tick_dirty:
            items = []
            for symbol in sorted(self._tick_dirty):
                engine = self.scanner.engines[symbol]
                forming = {str(tf): bar_dict(b) for tf in tfs if (b := engine.forming(tf)) is not None}
                items.append({"symbol": symbol, "price": engine.last_price, "ts": engine.last_ts,
                              "change_pct": engine.change_pct(), "forming": forming})
            self._tick_dirty.clear()
            self.hub.broadcast({"type": "ticks", "items": items})
        for symbol in sorted(self._structure_dirty):
            engine = self.scanner.engines[symbol]
            payload = {str(tf): structure_payload(engine, tf) for tf in tfs}
            self.hub.broadcast({"type": "structure", "symbol": symbol, "frames": payload})
        self._structure_dirty.clear()

    def overview_message(self, min_score: int = 0) -> dict[str, Any]:
        rows = [overview_row(e, min_score) for e in self.scanner.engines.values()]
        return {"type": "overview", "status": self.status, "error": self.error, "rows": rows}

    def meta(self) -> dict[str, Any]:
        cfg = self.scanner.cfg
        return {"feed": self.feed.name, "simulated": self.feed.name == "simulated", "status": self.status,
                "error": self.error, "symbols": self.scanner.symbols, "timeframes": list(cfg.timeframes),
                "alert_score": self.alert_score, "weights": cfg.weights.as_dict()}


def _event_symbol(ev: object) -> str | None:
    if isinstance(ev, ZoneEvent):
        return ev.zone.symbol
    if isinstance(ev, (SweepEvent, LevelEvent)):
        return ev.level.symbol
    if isinstance(ev, StructureBreak):
        return ev.symbol
    return None


def create_app(feed_factory: Callable[[], Feed], cfg: ScannerConfig | None = None, alert_score: int = 60) -> FastAPI:
    holder: dict[str, Runtime] = {}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        feed = feed_factory()
        runtime = Runtime(feed, cfg or ScannerConfig(), alert_score)
        holder["rt"] = runtime
        tasks = [asyncio.create_task(runtime.run()), asyncio.create_task(runtime.pump())]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await feed.close()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    app = FastAPI(title="obscan", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    def rt() -> Runtime:
        return holder["rt"]

    def engine_for(symbol: str):
        engine = rt().scanner.engines.get(symbol)
        if engine is None:
            raise HTTPException(404, f"unknown symbol {symbol!r}")
        return engine

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/api/meta")
    async def meta() -> dict[str, Any]:
        return rt().meta()

    @app.get("/api/overview")
    async def overview(min_score: int = Query(0, ge=0, le=100)) -> dict[str, Any]:
        return rt().overview_message(min_score)

    @app.get("/api/chart/{symbol}")
    async def chart(
        symbol: str, tf: int = Query(5), limit: int = Query(500, ge=10, le=MAX_CHART_BARS)
    ) -> dict[str, Any]:
        engine = engine_for(symbol)
        if tf not in rt().scanner.cfg.timeframes:
            raise HTTPException(400, f"tf must be one of {list(rt().scanner.cfg.timeframes)}")
        return chart_payload(engine, tf, limit)

    @app.get("/api/alerts")
    async def alerts(limit: int = Query(100, ge=1, le=300)) -> dict[str, Any]:
        return {"alerts": list(rt().alerts)[-limit:]}

    @app.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        await socket.accept()
        runtime = rt()
        queue = runtime.hub.register()

        async def sender() -> None:
            while True:
                await socket.send_text(await queue.get())

        send_task = asyncio.create_task(sender())
        try:
            await socket.send_text(json.dumps({"type": "hello", "meta": runtime.meta(),
                                               "alerts": list(runtime.alerts)[-50:]}))
            await socket.send_text(json.dumps(runtime.overview_message()))
            while True:
                await socket.receive_text()  # we only listen to notice disconnects
        except WebSocketDisconnect:
            pass
        finally:
            runtime.hub.unregister(queue)
            send_task.cancel()

    return app
