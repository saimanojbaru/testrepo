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

from .calendar import corporate_actions, parse_events
from .chain import chain_view
from .chainrec import ChainRecorder, Snapshot
from .chainrec import take as chain_take
from .config import ORDERS_SHUT_MIN, ScannerConfig
from .costs import after_costs
from .drivers import PriceBook
from .evidence import GRADE_EDGE_R, evidence_payload
from .expireddesk import ExpiredDesk
from .factors import inventory_payload
from .feeds.base import Feed
from .feeds.optionstream import Link, OptionStream, link_for
from .guide import guide_payload, with_plain
from .index_members import FITTED
from .indices import canonical_index
from .journal import SCHEMA_VERSION, Journal, changed_keys, day_name
from .linkage import flip_map
from .live import complete_login, login_url, make_feed, scanner_config
from .net import BrokerError, Http, UrllibHttp
from .news import ALL_SOURCES, FILING, LIVE_SOURCES, SAMPLE
from .newsdesk import NewsBook, NewsDesk, SourceState, off_message
from .newsexport import export as news_export
from .newsexport import path as news_export_path
from .newsimpact import event_kind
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
    StrategySettings,
    apply_update,
    display_symbol,
    public_view,
)
from .shadow import UNDERLYING as SHADOW_INDEX
from .shadow import Got, Job, got_from
from .shadow import legs as shadow_legs
from .stocknames import FNO_NAMES
from .strategies import BookQuotes, Filing, Filings, prev_session_close
from .strategydesk import TRADE_VALUE, Context, StrategyDesk, paper_cost_bps
from .telegram import TelegramBot, TelegramClient, detect_chats
from .timeutil import day_start_utc, ist_day
from .tradelog import TradeIndex

log = logging.getLogger(__name__)
MAX_CHART_BARS = 2000
ALERTS_LIMIT = 300
NEWS_MODES = ("settings", "live", "sample", "off")  # settings: live when Settings > News is on
TRACK_KEYS_MAX = 60  # rows one tracker refresh may name (a screen names the rows it shows)
STRATEGY_STEP_SEC = 1.0   # the paper strategies look at the prices about once a second
OPTION_STEP_SEC = 1.0     # NIFTY option snapshots: the chain recorder's and the shadow bucket's, on a loop of their own
STREAM_STEP_SEC = 0.5     # the option stream's check: it closes within this of the stock feed dropping
FILINGS_EVERY_SEC = 15    # the night's filings are read from the news record at most this often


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
        stream_factory: Callable[[Link], OptionStream] = OptionStream,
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
        # The Signals tab's paper strategies: kept across restarts, so a Settings save cannot drop an open paper trade.
        self.strategies = StrategyDesk(store.path.parent / "strategies" if store is not None else None,
                                       self._strategy_cost, universe=FNO_NAMES)
        self._strategy_prefs = StrategySettings()
        # The NIFTY option-chain recorder: one CSV a day beside the settings, shared from the Signals tab.
        self.chain = ChainRecorder(store.path.parent / "chain" if store is not None else None)
        # Settings, Tools: expired option history from Upstox (read-only, outside market hours); outlives restarts.
        self.expired = ExpiredDesk(store.path.parent / "expired" if store is not None else None, store)
        # NIFTY option prices on a connection of their own, for the recorder and the shadow bucket: one per login,
        # kept across restarts, so a Settings save neither forgets the day's connections nor a stop for the day.
        self._stream_factory = stream_factory
        self._stream_kept: tuple[tuple[str, str, str], OptionStream] | None = None
        self.stream: OptionStream | None = None  # this runtime's (None: a practice feed, or no login)
        self._nse_ticked = False
        self._filings_cache: tuple[int, int, Filings] | None = None

    # ----- lifecycle -------------------------------------------------------------------------
    def settings(self) -> Settings:
        return self.store.load() if self.store else Settings()

    def _build(self, settings: Settings) -> Runtime:
        cfg = self._cfg or scanner_config(settings)
        score = self._alert_score if self._alert_score is not None else settings.alert_score
        error = None
        try:
            feed = (self._feed_factory() if self._feed_factory
                    else make_feed(settings, self.http, cache_dir=self._cache_dir(),
                                   also=strategy_universe(settings)))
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
        self.stream = self._option_stream(settings, feed.name) if error is None else None
        runtime.options.stream = self.stream if settings.strategies.stream else None  # off: every ask is a request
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
        return TelegramBot(client, tg.chat_id, lambda: self.runtime, news=self.news_message,
                           strategies=self.strategies_message)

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
        self._strategy_prefs, self._nse_ticked = settings.strategies, "nse" in settings.news.sources
        self.strategies.book.fno = settings.strategies.fno  # recorded in each paper trade's settings fingerprint
        self._filings_cache = None
        if settings.strategies.enabled:
            if not self.strategies.loaded:
                self.strategies.load(int(time.time()))
            self._tasks.append(asyncio.create_task(self._strategy_loop()))
        self._tasks.append(asyncio.create_task(self._option_loop()))  # the recorder runs with Signals off too
        if self.stream is not None:
            self._tasks.append(asyncio.create_task(self._stream_loop()))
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

    def news_export_file(self, name: str) -> Path | None:
        """A file of the Events tab's latest export (the saved news, its price record), by name: the download."""
        return news_export_path(self._news_books["live"], name)

    def news_message(self) -> dict[str, Any]:
        """The News tab's list, newest first (display only: it feeds no alert, grade or plan)."""
        if self.news is not None:
            return self.news.message()
        n = self.settings().news
        none_ticked = self.news_mode in ("settings", "live") and n.enabled and not n.sources
        return off_message(int(time.time()), "No source is ticked in Settings, Events (news)." if none_ticked
                           else "News is off. Turn it on in Settings, Events (news).")

    # ----- the Signals tab: two paper strategies on the live feed -----------------------------------------
    async def _strategy_loop(self) -> None:
        while True:
            await asyncio.sleep(STRATEGY_STEP_SEC)
            try:
                self.strategy_step()
            except Exception:  # a broken step must not stop the scanner; the next second tries again
                log.exception("strategy step failed")

    def strategy_step(self) -> list[dict[str, Any]]:
        """Move the paper strategies on to now, deliver their alerts and refresh the open tabs. Returns the alerts."""
        rt = self.runtime
        if rt is None or rt.error is not None or rt.practice:
            return []  # no live prices: the practice feed has no pre-open, and its tab shows made-up rows
        now = rt.exchange_now()
        self.strategies.keep_refs(now, rt.prices)
        quotes = self._strategy_quotes(rt, now)
        events = self.strategies.step(now, quotes, self._night_filings(now))
        if not events:
            return []
        alerts = self.strategies.alerts(events, now, TRADE_VALUE, self._strategy_prefs.alerts, quotes.value_cr)
        for alert in alerts:
            self._deliver_strategy(alert)
        self.hub.broadcast({**self.strategies_message(), "alerts_sent": alerts})
        return alerts

    async def _option_loop(self) -> None:
        while True:
            await asyncio.sleep(OPTION_STEP_SEC)
            try:
                await self.option_step()
            except Exception:  # the recorder and the shadow bucket must never stop the scanner or the registered test
                log.exception("option step failed")

    async def option_step(self) -> bool:
        """NIFTY option snapshots, read-only: the chain recorder's every five seconds and the shadow bucket's quotes
        when its experiments (paper only) need them, in one broker request off the event loop. The recorder writes
        every snapshot, so its file holds the quotes the shadow fills used. Returns whether the shadow bucket
        changed. Never in practice: its prices are made up."""
        rt = self.runtime
        if rt is None or self._chain_blocked(rt) is not None:
            return False
        assert rt.options is not None
        now, prices = rt.exchange_now(), rt.prices
        run = self.strategies.shadow_run
        job = (run.due(now, lambda ts: prices.at(SHADOW_INDEX, ts, stale_min=0))
               if self._strategy_prefs.enabled and self.strategies.loaded else None)
        record = self.chain.claim(now, with_quotes=job is not None and job.kind != "warm")
        if job is None and not record:
            return False
        spot = prices.at(SHADOW_INDEX, now, stale_min=1) or prices.last.get(SHADOW_INDEX) or prices.prev.get(
            SHADOW_INDEX)
        try:
            got: Got | Exception | None = await asyncio.to_thread(
                _option_moment, rt.options, job, spot, record, set(rt.scanner.symbols), rt.exchange_now, self.chain)
        except Exception as exc:  # the network, the login, a contract list that would not load
            got = exc
            if record:
                self.chain.failed(rt.exchange_now(), exc)
        if job is None or got is None:
            return False
        changed = run.done(job, got, rt.exchange_now())
        if changed:
            self.hub.broadcast(self.strategies_message())
        return changed

    def _option_stream(self, settings: Settings, feed_name: str) -> OptionStream | None:
        """The option stream for the broker the feed uses (None for the practice feeds and without a login): the one
        kept for the same login, else a new one."""
        if feed_name not in ("upstox", "kite"):
            return None
        auth = settings.auth(feed_name)
        link = link_for(feed_name, auth.api_key, auth.access_token, self._token_of)
        if link is None:
            return None
        login = (feed_name, auth.api_key, auth.access_token)
        if self._stream_kept is None or self._stream_kept[0] != login:
            self._stream_kept = (login, self._stream_factory(link))
        return self._stream_kept[1]

    def _token_of(self, key: str) -> int | None:
        """A Kite contract's instrument token, from the day's contract list of the desk running now."""
        desk = self.runtime.options if self.runtime is not None else None
        return desk.token_of(key) if desk is not None else None

    async def _stream_loop(self) -> None:
        while True:
            await asyncio.sleep(STREAM_STEP_SEC)
            try:
                self.stream_step()
            except Exception:  # the stream must never stop the scanner: the next check tries again
                log.exception("option stream step failed")

    def stream_step(self) -> None:
        """Starts the option stream when it may run and closes it when it may not (``OptionStream.step``)."""
        rt, stream = self.runtime, self.stream
        if rt is None or stream is None:
            return
        stream.step(getattr(rt.feed, "connected", None), self._strategy_prefs.stream)

    def _chain_blocked(self, rt: Runtime | None) -> str | None:
        """Why no option snapshot can be taken now, in words; None when it can."""
        if rt is None:
            return "Not recording: the scanner is not running."
        if rt.practice:
            return "Not recording on the practice feed: its prices are made up."
        if rt.error is not None:
            return "Not recording: the feed is not running. Log in to your broker (Settings) to record."
        if rt.options is None:
            return "Not recording: this feed has no option quotes."
        return None

    def _deliver_strategy(self, alert: dict[str, Any]) -> None:
        """To the phone and Telegram, beside the zone alerts' router: its caps and windows are for zone alerts."""
        outputs = [*self.sinks, *([self.bot.on_alert] if self.bot is not None else [])]
        for sink in outputs:
            try:
                sink(alert)
            except Exception:
                log.exception("strategy alert sink failed")

    def _strategy_cost(self, price: float) -> float:
        """Round-trip costs in bps for a paper trade of Rs 2 lakh, as the research sized them: the stock future's
        charges when that is how you trade (Settings, How you trade), else an intraday cash trade's, plus slippage."""
        rt = self.runtime
        instrument = rt.instrument if rt is not None else self.settings().notify.instrument
        return paper_cost_bps(instrument)

    def _strategy_quotes(self, rt: Runtime, now: int) -> BookQuotes:
        """The feed's prices for the strategies, with the session before's 15:29 prices as the gaps' base, less the
        stocks with a split, bonus or demerger entered for today in Settings."""
        day = ist_day(now)
        split = [s for s, ex in corporate_actions(rt.events, list(rt.prices.last), day).items() if ex == day]
        return BookQuotes(rt.prices, self.strategies.refs_for(day), split)

    def _night_filings(self, now: int) -> Filings | None:
        """The night's exchange filings (15:30 the session before to 09:07), from the live news record. None: news is
        off. News reports are left out: neither rule reads them."""
        desk = self.news
        if desk is None or desk.mode != "live":
            return None
        day = ist_day(now)
        cached = self._filings_cache
        if cached is not None and cached[0] == day and 0 <= now - cached[1] < FILINGS_EVERY_SEC:
            return cached[2]
        start, end = prev_session_close(day), day_start_utc(day) + ORDERS_SHUT_MIN * 60
        rows: list[Filing] = []
        for item in self._news_books["live"].window(start, end, now):
            if item.kind != FILING:
                continue
            at = item.published if item.published is not None else item.recorded
            spec = ALL_SOURCES.get(item.source)
            for symbol in item.symbols:
                rows.append(Filing(symbol, at, item.text, event_kind(item), spec.name if spec else item.source, True,
                                   item.link))
        filings = Filings(rows, desk.coverage("nse"))
        self._filings_cache = (day, now, filings)
        return filings

    def strategies_message(self) -> dict[str, Any]:
        """The Signals tab: the day's ideas and paper trades with their result after costs, and the tally."""
        rt = self.runtime
        live = rt is not None and rt.error is None
        now = rt.exchange_now() if rt is not None else int(time.time())
        prefs = self._strategy_prefs
        news = "off" if self.news is None or self.news.mode != "live" else ("on" if self._nse_ticked else "no_nse")
        quotes = self._strategy_quotes(rt, now) if live and rt is not None else None
        ctx = Context(feed=("sim" if rt.practice else rt.feed.name) if live and rt is not None else "none",
                      news=news, covered=self.news.coverage("nse") if news == "on" and self.news else None,
                      trade_value=TRADE_VALUE,
                      instrument="futures" if rt is not None and rt.instrument == "futures" else "cash",
                      universe=len(quotes.stocks()) if quotes is not None else 0, alerts=prefs.alerts)
        chain = self.chain.view(now, self._chain_blocked(rt))
        if self.stream is not None:
            chain["stream"] = self.stream.view()  # where the recorder's and the shadow fills' prices come from
        return {**self.strategies.message(now, quotes, ctx), "enabled": prefs.enabled, "chain": chain}

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self.stream is not None:  # first, so the stock feed's next connection never meets this one
            with contextlib.suppress(Exception):
                await asyncio.to_thread(self.stream.halt)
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
            if route == "/api/expired" or route.startswith("/api/expired/"):
                return await self.expired.handle(method, route, body or {})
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
        if route == "/api/strategies":  # the Signals tab: shown with or without a broker
            return self.strategies_message()
        if route == "/api/chain":  # the option-chain recorder's days on the phone
            rt = self.runtime
            return self.chain.view(rt.exchange_now() if rt is not None else int(time.time()), self._chain_blocked(rt))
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
        if route == "/api/news/export":  # the Events tab's Share: the last 7 days of saved items and their prices
            return await asyncio.to_thread(news_export, self._news_books["live"], int(time.time()), self._news_prices)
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


def _option_moment(desk: OptionDesk, job: Job | None, spot: float | None, record: bool, watched: set[str],
                   clock: Callable[[], float], recorder: ChainRecorder) -> Got | None:
    """One snapshot for both: the shadow job's legs and, when ``record``, the recorder's band, asked of the broker in
    one request; the recorder writes it all and the job's quotes come out of it. Runs off the event loop."""
    expiry, wanted = shadow_legs(desk, job, watched, clock) if job is not None else (None, [])
    snap: Snapshot = chain_take(desk, spot or (job.spot if job is not None else None), wanted, record, watched, clock)
    if record:
        try:
            recorder.write(snap)
        except OSError as exc:  # a full disk must not cost the shadow bucket its fills
            recorder.failed(snap.at, exc)
    return got_from(snap.at, expiry, wanted, snap.quotes) if job is not None else None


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


def strategy_universe(settings: Settings) -> tuple[str, ...]:
    """The stocks a live feed also prices for the Signals tab: the F&O list, the only stocks the rules read. Quotes
    only: they get no history and no zone engine."""
    s = settings.strategies
    return tuple(FNO_NAMES) if s.enabled and s.fno else ()
