"""Owns the running scanner, restarts it when settings change, and answers API requests.

The same ``dispatch`` serves the desktop web server and the Android WebView bridge, so the
browser UI behaves identically in both places.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from .calendar import parse_events
from .chain import chain_view
from .config import ScannerConfig
from .costs import after_costs
from .drivers import PriceBook
from .evidence import GRADE_EDGE_R, evidence_payload
from .factors import inventory_payload
from .feeds.base import Feed
from .guide import guide_payload, with_plain
from .index_members import FITTED
from .indices import canonical_index
from .journal import SCHEMA_VERSION, Journal, changed_keys, day_name
from .linkage import flip_map
from .live import complete_login, login_url, make_feed, scanner_config
from .net import BrokerError, Http, UrllibHttp
from .news import LIVE_SOURCES, SAMPLE
from .newsdesk import NewsBook, NewsDesk, SourceState, off_message
from .newsprice import NewsPrices
from .newstrack import NewsTracker
from .options import NoPlan, OptionDesk, option_inputs, price_inputs, summary
from .optwatch import OptionWatch
from .priority import NotifyPrefs, Router, parse_windows
from .profiles import describe
from .protocol import REGISTERED
from .review import TRADES_MAX, TRADES_SHOWN, export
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
from .tradelog import TradeIndex

log = logging.getLogger(__name__)
MAX_CHART_BARS = 2000
ALERTS_LIMIT = 300
NEWS_MODES = ("settings", "live", "sample", "off")  # settings: live when Settings > News is on
TRACK_KEYS_MAX = 60  # rows one tracker refresh may name (a screen names the rows it shows)


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _keys(query: dict[str, str]) -> list[str] | None:
    """The row keys a screen names, one a line (a key is a link's host and path: never a line break); None: all."""
    raw = query.get("keys")
    if raw is None:
        return None
    keys = [k for k in raw.split("\n") if k]
    if len(keys) > TRACK_KEYS_MAX:
        raise ApiError(400, f"at most {TRACK_KEYS_MAX} keys")
    return keys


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
        news_mode: str = "off",
    ) -> None:
        if news_mode not in NEWS_MODES:
            raise ValueError(f"news mode must be one of {NEWS_MODES}")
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
        # The journal sits next to the settings file (the app's private folder on Android).
        self.journal = Journal(store.path.parent / "journal") if store is not None else None
        self.trade_index = TradeIndex(self.journal) if self.journal is not None else None  # the Research tab
        # The News tab: its record outlives restarts, so an item keeps the time it first arrived. Practice samples
        # never touch the saved record.
        self.news_mode = news_mode
        started = int(time.time())
        self._news_books = {"live": NewsBook(store.path.parent / "news" if store is not None else None, started),
                            "sample": NewsBook(None, started)}
        self._news_states: dict[str, dict[str, SourceState]] = {"live": {}, "sample": {}}  # kept across restarts
        # The price around each live item, from the prices the feed already sends: observation only.
        self._news_prices = NewsPrices(store.path.parent / "newsprice" if store is not None else None,
                                       self._price_book, self._trade_value)
        # The live tracker on each item: the price before its news and since (kept across restarts, in memory).
        # Practice items are made up, so they are tracked from their arrival on the practice feed's own clock.
        self._news_trackers = {"live": NewsTracker(self._price_book),
                               "sample": NewsTracker(self._price_book, practice=True)}
        self.news: NewsDesk | None = None

    # ----- lifecycle -------------------------------------------------------------------------
    def settings(self) -> Settings:
        return self.store.load() if self.store else Settings()

    def _build(self, settings: Settings) -> Runtime:
        cfg = self._cfg or scanner_config(settings)
        score = self._alert_score if self._alert_score is not None else settings.alert_score
        error = None
        try:
            feed = (self._feed_factory() if self._feed_factory
                    else make_feed(settings, self.http, cache_dir=self._cache_dir()))
        except ValueError as exc:
            feed, error = IdleFeed([display_symbol(s) for s in settings.symbols]), str(exc)
        self.bot = self._make_bot(settings)
        sinks = [*self.sinks, *([self.bot.on_alert] if self.bot else [])]
        routers = {"phone": Router(_prefs(settings, settings.notify.level))}
        if self.bot is not None:
            routers["telegram"] = Router(_prefs(settings, settings.notify.telegram_level))
        runtime = Runtime(feed, cfg, score, hub=self.hub, sinks=sinks, routers=routers, journal=self.journal)
        runtime.trade_index = self.trade_index
        n = settings.notify
        runtime.options = _desk(settings, feed.name, self.http, runtime.exchange_now)
        runtime.risk_per_trade = n.risk_per_trade
        runtime.max_spread_pct = n.max_spread_pct
        runtime.set_instrument(n.instrument, n.trade_value)
        runtime.set_profile(n.profile, n.risk_per_trade)
        runtime.events = parse_events(settings.events)
        if error is None:
            runtime.option_watch = OptionWatch(runtime.options, n.risk_per_trade, n.max_spread_pct)
        runtime.session_info = {"config_hash": config_hash(cfg, settings, score), "weights_version": FITTED,
                                "schema": SCHEMA_VERSION, "profile": n.profile}
        if error:
            runtime.status, runtime.error = "needs setup", error
        return runtime

    def _cache_dir(self) -> Path | None:
        """Warm-up history cache beside the settings file (the app's private folder on Android)."""
        path = getattr(self.store, "path", None)
        return Path(path).parent / "cache" if path is not None else None

    def _make_bot(self, settings: Settings) -> TelegramBot | None:
        tg = settings.telegram
        if not (tg.enabled and tg.bot_token and tg.chat_id):
            return None
        try:
            client = TelegramClient(tg.bot_token, self.http)
        except ValueError as exc:
            log.warning("telegram disabled: %s", exc)
            return None
        return TelegramBot(client, tg.chat_id, lambda: self.runtime, news=self.news_message)

    async def start(self) -> None:
        settings = self.settings()
        runtime = self._build(settings)
        self.runtime = runtime
        self._tasks = [asyncio.create_task(runtime.pump())]
        if runtime.error is None:
            self._tasks.append(asyncio.create_task(runtime.run()))
        if self.bot is not None:
            self._tasks.append(asyncio.create_task(self.bot.run()))
        self.news = self._news_desk(settings)
        if self.news is not None:  # needs no broker: news runs even while the feed waits for a login
            self._tasks.append(asyncio.create_task(self.news.run(self.hub.broadcast)))
        self.hub.broadcast(self.hello())

    def _news_desk(self, settings: Settings) -> NewsDesk | None:
        mode = self.news_mode
        if mode == "settings":
            mode = "live" if settings.news.enabled else "off"
        if mode == "off":
            return None
        specs = (SAMPLE,) if mode == "sample" else tuple(s for s in LIVE_SOURCES if s.key in settings.news.sources)
        return NewsDesk(self._news_books[mode], specs, mode, watch=self._watchlist, kept=self._news_states[mode],
                        prices=self._news_prices if mode == "live" else None,
                        tracker=self._news_trackers[mode]) if specs else None

    def _price_book(self) -> PriceBook | None:
        """The feed's prices, once it has sent any (with no broker linked there is nothing to check against)."""
        rt = self.runtime
        return rt.prices if rt is not None and rt.error is None and rt.prices.last else None

    def _trade_value(self) -> float:
        return self.runtime.trade_value if self.runtime is not None else self.settings().notify.trade_value

    def _watchlist(self) -> tuple[str, ...]:
        if self.runtime is not None:
            return tuple(self.runtime.scanner.symbols)
        return tuple(display_symbol(s) for s in self.settings().symbols)

    def news_message(self) -> dict[str, Any]:
        """The News tab's list, newest first (display only: it feeds no alert, grade or plan)."""
        if self.news is not None:
            return self.news.message()
        n = self.settings().news
        none_ticked = self.news_mode in ("settings", "live") and n.enabled and not n.sources
        return off_message(int(time.time()), "No source is ticked in Settings, Events (news)." if none_ticked
                           else "News is off. Turn it on in Settings, Events (news).")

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
        return {"type": "hello", "meta": rt.meta(), "alerts": [with_plain(a) for a in list(rt.alerts)[-50:]]}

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
            if method == "GET" and route.startswith("/api/option/"):
                return await self._option(urllib.parse.unquote(route[len("/api/option/"):]))
            if method == "GET" and route.startswith("/api/flow/chain/"):
                return await self._chain(urllib.parse.unquote(route[len("/api/flow/chain/"):]))
            if method == "GET" and route in ("/api/review", "/api/review/export"):
                return await self._review(route, query)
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
        if route == "/api/guide":  # needs no running scanner: the guide is readable while the feed starts
            return guide_payload()
        if route == "/api/news":  # nor does the news, which needs no broker
            return self.news_message()
        if route == "/api/news/track":  # the live tracker's numbers, refreshed every few seconds by the Events tab
            return self.news.track_message(_keys(query)) if self.news is not None else {
                "type": "news_track", "mode": "off", "now": int(time.time()), "feed": "none", "opens": None,
                "items": {}}
        rt = self._rt()
        if route == "/api/meta":
            return rt.meta()
        if route == "/api/hello":
            return self.hello()
        if route == "/api/overview":
            return rt.overview_message(_int(query, "min_score", 0, 0, 100))
        if route == "/api/pulse":
            return rt.pulse_message(with_paths=query.get("paths") == "1")
        if route == "/api/flow":
            return rt.flow_message()
        if route == "/api/board":
            return rt.board_message()
        if route == "/api/alerts":
            return {"alerts": [with_plain(a) for a in list(rt.alerts)[-_int(query, "limit", 100, 1, ALERTS_LIMIT):]]}
        if route == "/api/record":
            return rt.record()
        if route == "/api/health":
            return self._health(rt)
        if route == "/api/evidence":
            return {**evidence_payload(), "protocol": rt.record()["protocol"], "instrument": rt.instrument,
                    "profile": rt.desk.status(), "profile_choices": describe(rt.instrument, rt.desk.risk_per_trade),
                    "factors": inventory_payload()}
        if route.startswith("/api/flip/"):
            return self._flip(rt, urllib.parse.unquote(route[len("/api/flip/"):]), query)
        if route == "/api/journal":
            return self._journal(query)
        if route.startswith("/api/chart/"):
            return self._chart(rt, urllib.parse.unquote(route[len("/api/chart/"):]), query)
        if route == "/api/settings":
            return settings_view(self._store().load())
        raise ApiError(404, f"no route {route}")

    async def _option(self, symbol: str) -> dict[str, Any]:
        rt = self._rt()
        engine = rt.scanner.engines.get(symbol)
        if engine is None or rt.options is None:
            raise ApiError(404, f"unknown symbol {symbol!r}")
        try:
            inputs = option_inputs(engine)  # on the engine's thread
        except NoPlan as exc:
            raise ApiError(409, str(exc)) from exc
        plan = await asyncio.to_thread(price_inputs, rt.options, inputs, set(rt.scanner.symbols),
                                       rt.risk_per_trade, rt.max_spread_pct)
        engine_entry, stop = inputs["entry"], inputs["stop"]
        chosen = summary(plan)
        plan["costs"] = after_costs(inputs["grade"], engine_entry, stop, rt.trade_value, chosen)
        plan["instrument"] = rt.instrument
        return plan

    async def _chain(self, symbol: str) -> dict[str, Any]:
        """The Flow tab's option layer for one index or stock: levels, never a plan."""
        rt = self._rt()
        engine = rt.scanner.engines.get(symbol)
        if engine is None:
            raise ApiError(404, f"{symbol} is not on the watchlist")
        if rt.options is None:
            raise ApiError(503, "starting")
        spot = engine.last_price
        if spot is None:
            raise ApiError(409, f"no price for {symbol} yet")
        return await asyncio.to_thread(chain_view, rt.options, symbol, spot, set(rt.scanner.symbols),
                                       rt.oi_baseline, rt.max_spread_pct)

    async def _review(self, route: str, query: dict[str, str]) -> dict[str, Any]:
        """The Research tab, or one of its tables as CSV (every trade, not just the latest). Built in a worker
        thread: past days come from the trade index, and a year of trades is too much work for the loop."""
        rt = self._rt()
        if route == "/api/review/export":
            what = query.get("what", "trades")
            if what not in ("trades", "slices"):
                raise ApiError(400, "what must be trades or slices")
            review = await asyncio.to_thread(rt.review_work(limit=None))
            return export(review, what, day_name(rt.exchange_now()))
        return await asyncio.to_thread(rt.review_work(_int(query, "limit", TRADES_SHOWN, 1, TRADES_MAX)))

    def _health(self, rt: Runtime) -> dict[str, Any]:
        """One look at whether the numbers on screen can be trusted right now."""
        pulse = rt.pulse_message()
        stale = [t["symbol"] for t in (*pulse["tiles"], *pulse["indices"]) if t.get("stale")]
        return {"status": rt.status, "feed": rt.feed.name, "practice": rt.practice, "error": rt.error,
                "feed_error": rt.feed_error, "stale": stale, "open_plans": rt.tracker.pending(),
                "journal": self.journal is not None, "channels": sorted(rt.routers), **rt.health(),
                **rt.session_info}

    def _flip(self, rt: Runtime, name: str, query: dict[str, str]) -> dict[str, Any]:
        index = canonical_index(name)
        raw = query.get("points")
        try:
            points = float(raw) if raw else None
        except ValueError as exc:
            raise ApiError(400, "points must be a number") from exc
        fm = flip_map(index, rt.prices, rt.refresh_setups(), points) if index else None
        if fm is None:
            raise ApiError(404, f"no live basket for {name!r}")
        return fm

    def _journal(self, query: dict[str, str]) -> dict[str, Any]:
        if self.journal is None:
            raise ApiError(404, "the journal is not available in this mode")
        day = query.get("day")
        if not day:
            return {"days": self.journal.days()}
        return {"day": day, "rows": self.journal.read(day)}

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
            if self.journal is not None:
                self.journal.write("settings", time.time(), changed=changed_keys(body))
            await self.restart()
            return settings_view(updated)
        if route == "/api/login/url":
            return {"url": login_url(store.load(), _broker(body))}
        if route == "/api/login/complete":
            broker = _broker(body)
            updated = await asyncio.to_thread(complete_login, store.load(), broker,
                                              str(body.get("redirect", "")), self.http)
            store.save(_switch_feed(updated, broker))
            await self.restart()
            return settings_view(store.load())
        if route == "/api/notify/snooze":
            return self._snooze(body)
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

    def _snooze(self, body: dict[str, Any]) -> dict[str, Any]:
        rt = self._rt()
        symbol = str(body.get("symbol", "")).strip().upper()
        if not symbol:
            raise ApiError(400, "symbol is required")
        try:
            minutes = int(body.get("minutes", 60))
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "minutes must be a whole number") from exc
        if not 1 <= minutes <= 1440:
            raise ApiError(400, "minutes must be between 1 and 1440")
        until = int(rt.exchange_now()) + minutes * 60
        for router in rt.routers.values():
            router.snooze(symbol, until)
        return {"symbol": symbol, "until": until}

    def _telegram_client(self, settings: Settings) -> TelegramClient:
        if not settings.telegram.bot_token:
            raise ApiError(400, "set the Telegram bot token first (from @BotFather)")
        return TelegramClient(settings.telegram.bot_token, self.http)


def config_hash(cfg: ScannerConfig, settings: Settings, alert_score: int) -> str:
    """Twelve hex digits that change whenever anything shaping an alert changes (never a secret):
    the scanner settings, the alert threshold, the instrument and its cost inputs, the measured edges."""
    n = settings.notify
    body = {"scanner": repr(cfg), "alert_score": alert_score, "instrument": n.instrument,
            "trade_value": n.trade_value, "max_spread_pct": n.max_spread_pct, "edges": GRADE_EDGE_R}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:12]


def settings_view(settings: Settings) -> dict[str, Any]:
    """Settings as the screen shows them, with each risk profile's measured record for the instrument chosen there,
    so the choice is made seeing how often each one lost."""
    n = settings.notify
    return {**public_view(settings, time.time()), "profile_choices": describe(n.instrument, n.risk_per_trade),
            "registered": REGISTERED}


def _desk(settings: Settings, feed_name: str, http: Http, practice_clock: Callable[[], float]) -> OptionDesk:
    """Real quotes need the broker the feed uses; the practice feeds get a practice chain, on the practice
    session's clock (a replay runs faster than the wall clock)."""
    if feed_name not in ("upstox", "kite"):
        return OptionDesk("sim", clock=practice_clock)
    auth = settings.auth(feed_name)
    return OptionDesk(feed_name, http, api_key=auth.api_key, token=auth.access_token)


def _prefs(settings: Settings, level: str) -> NotifyPrefs:
    n = settings.notify
    return NotifyPrefs(level, frozenset(n.core), frozenset(n.muted), n.cooldown_min, n.max_per_hour,
                       n.critical_per_hour, parse_windows(n.windows), n.digest_min)


def _broker(body: dict[str, Any]) -> str:
    broker = str(body.get("broker", ""))
    if broker not in BROKERS:
        raise ApiError(400, f"broker must be one of {list(BROKERS)}")
    return broker


def _switch_feed(settings: Settings, broker: str) -> Settings:
    """Logging in to a broker while on the simulator switches the live feed to that broker."""
    return replace(settings, feed=broker) if settings.feed == "sim" else settings
