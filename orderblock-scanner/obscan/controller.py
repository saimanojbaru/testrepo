"""Owns the running scanner, restarts it when settings change, and answers API requests.

The same ``dispatch`` serves the desktop web server and the Android WebView bridge, so the
browser UI behaves identically in both places.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from .config import ScannerConfig
from .feeds.base import Feed
from .live import complete_login, login_url, make_feed, scanner_config
from .net import BrokerError, Http, UrllibHttp
from .runtime import AlertSink, Hub, IdleFeed, Runtime
from .serialize import chart_payload
from .settings import (
    BROKERS,
    Settings,
    SettingsStore,
    apply_update,
    display_symbol,
    public_view,
)
from .telegram import TelegramBot, TelegramClient, detect_chats

log = logging.getLogger(__name__)
MAX_CHART_BARS = 2000
ALERTS_LIMIT = 300


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _int(query: dict[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = query.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ApiError(400, f"{name} must be an integer") from exc
    if not low <= value <= high:
        raise ApiError(400, f"{name} must be between {low} and {high}")
    return value


class Controller:
    def __init__(
        self,
        store: SettingsStore | None = None,
        feed_factory: Callable[[], Feed] | None = None,
        cfg: ScannerConfig | None = None,
        alert_score: int | None = None,
        http: Http | None = None,
    ) -> None:
        self.store = store
        self._feed_factory = feed_factory
        self._cfg = cfg
        self._alert_score = alert_score
        self.http = http or UrllibHttp()
        self.hub = Hub()  # survives restarts, so connected screens stay connected
        self.sinks: list[AlertSink] = []  # extra alert outputs (phone notifications)
        self.runtime: Runtime | None = None
        self.bot: TelegramBot | None = None
        self._tasks: list[asyncio.Task[Any]] = []
        self._lock: asyncio.Lock | None = None

    # ----- lifecycle -------------------------------------------------------------------------
    def settings(self) -> Settings:
        return self.store.load() if self.store else Settings()

    def _build(self, settings: Settings) -> Runtime:
        cfg = self._cfg or scanner_config(settings)
        score = self._alert_score if self._alert_score is not None else settings.alert_score
        error = None
        try:
            feed = self._feed_factory() if self._feed_factory else make_feed(settings, self.http)
        except ValueError as exc:
            feed, error = IdleFeed([display_symbol(s) for s in settings.symbols]), str(exc)
        self.bot = self._make_bot(settings)
        sinks = [*self.sinks, *([self.bot.on_alert] if self.bot else [])]
        runtime = Runtime(feed, cfg, score, hub=self.hub, sinks=sinks)
        if error:
            runtime.status, runtime.error = "needs setup", error
        return runtime

    def _make_bot(self, settings: Settings) -> TelegramBot | None:
        tg = settings.telegram
        if not (tg.enabled and tg.bot_token and tg.chat_id):
            return None
        try:
            client = TelegramClient(tg.bot_token, self.http)
        except ValueError as exc:
            log.warning("telegram disabled: %s", exc)
            return None
        return TelegramBot(client, tg.chat_id, tg.min_score, lambda: self.runtime)

    async def start(self) -> None:
        runtime = self._build(self.settings())
        self.runtime = runtime
        self._tasks = [asyncio.create_task(runtime.pump())]
        if runtime.error is None:
            self._tasks.append(asyncio.create_task(runtime.run()))
        if self.bot is not None:
            self._tasks.append(asyncio.create_task(self.bot.run()))
        self.hub.broadcast(self.hello())

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self.runtime is not None:
            with contextlib.suppress(Exception):
                await self.runtime.feed.close()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._tasks = []

    async def restart(self) -> None:
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            await self.stop()
            await self.start()

    def hello(self) -> dict[str, Any]:
        rt = self._rt()
        return {"type": "hello", "meta": rt.meta(), "alerts": list(rt.alerts)[-50:]}

    def _rt(self) -> Runtime:
        if self.runtime is None:
            raise ApiError(503, "starting")
        return self.runtime

    def _store(self) -> SettingsStore:
        if self.store is None:
            raise ApiError(404, "settings are not available in this mode")
        return self.store

    # ----- API -------------------------------------------------------------------------------
    async def dispatch(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        parts = urllib.parse.urlsplit(path)
        route = parts.path.rstrip("/") or "/"
        query = dict(urllib.parse.parse_qsl(parts.query))
        try:
            if method == "GET":
                return self._get(route, query)
            if method == "POST":
                return await self._post(route, body or {})
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        except BrokerError as exc:
            raise ApiError(502, str(exc)) from exc
        raise ApiError(405, f"{method} not allowed")

    def _get(self, route: str, query: dict[str, str]) -> dict[str, Any]:
        rt = self._rt()
        if route == "/api/meta":
            return rt.meta()
        if route == "/api/hello":
            return self.hello()
        if route == "/api/overview":
            return rt.overview_message(_int(query, "min_score", 0, 0, 100))
        if route == "/api/pulse":
            return rt.pulse_message(with_paths=query.get("paths") == "1")
        if route == "/api/alerts":
            return {"alerts": list(rt.alerts)[-_int(query, "limit", 100, 1, ALERTS_LIMIT):]}
        if route.startswith("/api/chart/"):
            return self._chart(rt, urllib.parse.unquote(route[len("/api/chart/"):]), query)
        if route == "/api/settings":
            return public_view(self._store().load(), time.time())
        raise ApiError(404, f"no route {route}")

    def _chart(self, rt: Runtime, symbol: str, query: dict[str, str]) -> dict[str, Any]:
        engine = rt.scanner.engines.get(symbol)
        if engine is None:
            raise ApiError(404, f"unknown symbol {symbol!r}")
        tfs = rt.scanner.cfg.timeframes
        tf = _int(query, "tf", tfs[0], 1, 1440)
        if tf not in tfs:
            raise ApiError(400, f"tf must be one of {list(tfs)}")
        return chart_payload(engine, tf, _int(query, "limit", 500, 10, MAX_CHART_BARS))

    async def _post(self, route: str, body: dict[str, Any]) -> dict[str, Any]:
        if route == "/api/restart":
            await self.restart()
            return {"ok": True}
        store = self._store()
        if route == "/api/settings":
            updated = apply_update(store.load(), body)
            store.save(updated)
            await self.restart()
            return public_view(updated, time.time())
        if route == "/api/login/url":
            return {"url": login_url(store.load(), _broker(body))}
        if route == "/api/login/complete":
            broker = _broker(body)
            updated = await asyncio.to_thread(complete_login, store.load(), broker,
                                              str(body.get("redirect", "")), self.http)
            store.save(_switch_feed(updated, broker))
            await self.restart()
            return public_view(store.load(), time.time())
        if route == "/api/telegram/test":
            client = self._telegram_client(store.load())
            chat = store.load().telegram.chat_id
            if not chat:
                raise ApiError(400, "set the chat id first (send /start to your bot, then Detect)")
            await asyncio.to_thread(client.send, chat, "obscan: test message - alerts will arrive here.")
            return {"ok": True}
        if route == "/api/telegram/detect":
            client = self._telegram_client(store.load())
            return {"chats": await asyncio.to_thread(detect_chats, client)}
        raise ApiError(404, f"no route {route}")

    def _telegram_client(self, settings: Settings) -> TelegramClient:
        if not settings.telegram.bot_token:
            raise ApiError(400, "set the Telegram bot token first (from @BotFather)")
        return TelegramClient(settings.telegram.bot_token, self.http)


def _broker(body: dict[str, Any]) -> str:
    broker = str(body.get("broker", ""))
    if broker not in BROKERS:
        raise ApiError(400, f"broker must be one of {list(BROKERS)}")
    return broker


def _switch_feed(settings: Settings, broker: str) -> Settings:
    """Logging in to a broker while on the simulator switches the live feed to that broker."""
    return replace(settings, feed=broker) if settings.feed == "sim" else settings
