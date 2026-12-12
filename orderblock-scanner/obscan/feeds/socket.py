"""Runs a blocking WebSocket client in a background thread and hands ticks to asyncio.

Reconnects with exponential backoff. Every connection attempt asks ``connect()`` for a
fresh URL and headers, because Upstox issues a one-time socket URL per connection.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import AsyncIterator, Callable
from typing import Any

from ..models import Tick

log = logging.getLogger(__name__)
QUEUE_LIMIT = 100_000
MAX_BACKOFF_SEC = 30.0
PING_INTERVAL_SEC = 20
PING_TIMEOUT_SEC = 10

WsFactory = Callable[..., Any]


def default_ws_factory(url: str, header: dict[str, str], on_open, on_message, on_error, on_close) -> Any:
    import websocket  # websocket-client: pure Python, works on desktop and Android

    return websocket.WebSocketApp(url, header=header, on_open=on_open, on_message=on_message,
                                  on_error=on_error, on_close=on_close)


class SocketRunner:
    def __init__(
        self,
        name: str,
        connect: Callable[[], tuple[str, dict[str, str]]],
        on_open: Callable[[Any], None],
        parse: Callable[[bytes], list[Tick]],
        ws_factory: WsFactory = default_ws_factory,
    ) -> None:
        self.name = name
        self._connect = connect
        self._on_open = on_open
        self._parse = parse
        self._factory = ws_factory
        self._stop = threading.Event()
        self._ws: Any = None
        self._thread: threading.Thread | None = None
        self._backoff = 1.0
        self.last_error: str | None = None
        self.connected = False

    def start(self, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue[Tick]) -> None:
        def put(tick: Tick) -> None:
            if queue.full():
                log.warning("%s: tick queue full, dropping tick", self.name)
                return
            queue.put_nowait(tick)

        def on_message(_ws: Any, message: bytes | str) -> None:
            if not isinstance(message, bytes):
                self._on_text(str(message))
                return
            try:
                ticks = self._parse(message)
            except ValueError as exc:
                log.warning("%s: undecodable frame (%s)", self.name, exc)
                return
            for tick in ticks:
                loop.call_soon_threadsafe(put, tick)

        def on_open(ws: Any) -> None:
            self.connected, self._backoff, self.last_error = True, 1.0, None
            log.info("%s connected", self.name)
            self._on_open(ws)

        def on_error(_ws: Any, error: Any) -> None:
            self.last_error = str(error)
            log.warning("%s socket error: %s", self.name, error)

        def on_close(_ws: Any, code: Any, reason: Any) -> None:
            self.connected = False
            log.info("%s socket closed: %s %s", self.name, code, reason)

        def run() -> None:
            while not self._stop.is_set():
                try:
                    url, header = self._connect()
                    self._ws = self._factory(url, header, on_open, on_message, on_error, on_close)
                    self._ws.run_forever(ping_interval=PING_INTERVAL_SEC, ping_timeout=PING_TIMEOUT_SEC)
                except Exception as exc:  # keep retrying: the user may log in again later
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    log.warning("%s connect failed: %s", self.name, self.last_error)
                self.connected = False
                if self._stop.wait(self._backoff):
                    break
                self._backoff = min(self._backoff * 2, MAX_BACKOFF_SEC)

        self._thread = threading.Thread(target=run, name=f"{self.name}-socket", daemon=True)
        self._thread.start()

    async def ticks(self) -> AsyncIterator[Tick]:
        """Start the socket thread and yield its ticks on the running event loop."""
        queue: asyncio.Queue[Tick] = asyncio.Queue(maxsize=QUEUE_LIMIT)
        self.start(asyncio.get_running_loop(), queue)
        while True:
            yield await queue.get()

    def _on_text(self, text: str) -> None:
        """Brokers send errors as JSON text (Kite: {"type": "error", "data": "..."})."""
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
        if isinstance(payload, dict) and payload.get("type") == "error":
            self.last_error = str(payload.get("data") or payload)
            log.warning("%s: %s", self.name, self.last_error)
        else:
            log.debug("%s text message: %s", self.name, text[:200])

    def stop(self) -> None:
        self._stop.set()
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception as exc:  # closing a dead socket can raise; nothing to recover
                log.debug("%s close: %s", self.name, exc)
        if self._thread is not None:
            self._thread.join(timeout=5)
