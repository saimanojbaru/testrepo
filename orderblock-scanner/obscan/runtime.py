"""The feed -> engine loop and its outputs, independent of any web framework.

Used by the FastAPI server on a desktop, by the Android app (through ``obscan.mobile``) and
by the headless Telegram bot.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from typing import Any

from .config import ScannerConfig
from .drivers import PriceBook, moves_with
from .drivers import snapshot as drivers_snapshot
from .engine import Scanner
from .feeds.base import Feed, FeedEvent
from .insights import Setup, build_setup
from .journal import Journal, PlanTracker, record
from .linkage import flip_map, impact_text, plan_impact
from .models import (
    Bar,
    BarClosed,
    Heartbeat,
    LevelEvent,
    StructureBreak,
    SweepEvent,
    Tick,
    ZoneEvent,
)
from .options import OptionDesk
from .priority import Classifier, Router
from .pulse import snapshot
from .serialize import (
    alert_for,
    bar_dict,
    overview_row,
    structure_payload,
)
from .timeutil import in_session

log = logging.getLogger(__name__)
TICK_PUSH_SEC = 0.25
PULSE_PUSH_SEC = 1.0
PATHS_PUSH_SEC = 15.0
CLIENT_QUEUE = 2000
WARMUP_YIELD_EVERY = 2000
STALE_SEC = 120  # no price for this long during market hours: the tile says so
PRACTICE_FEEDS = ("simulated", "replay")

AlertSink = Callable[[dict[str, Any]], None]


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


class IdleFeed:
    """Stands in when no real feed can start (e.g. the broker login expired), so the app can
    still show the reason and the settings screen."""

    name = "idle"
    needs_wall_clock = False

    def __init__(self, symbols: list[str]) -> None:
        self.symbols = symbols

    async def history(self) -> list[Bar]:
        return []

    async def stream(self) -> AsyncIterator[FeedEvent]:
        await asyncio.Event().wait()  # never yields
        yield Heartbeat(0)  # pragma: no cover - unreachable, makes this an async generator

    async def close(self) -> None:
        return None


class Runtime:
    def __init__(self, feed: Feed, cfg: ScannerConfig, alert_score: int, hub: Hub | None = None,
                 sinks: list[AlertSink] | None = None, routers: dict[str, Router] | None = None,
                 journal: Journal | None = None) -> None:
        self.feed = feed
        self.scanner = Scanner(feed.symbols, cfg)
        self.alert_score = alert_score
        self.hub = hub or Hub()
        self.sinks = sinks if sinks is not None else []
        self.alerts: deque[dict[str, Any]] = deque(maxlen=300)
        self.status = "starting"
        self.error: str | None = None
        self._tick_dirty: set[str] = set()
        self._structure_dirty: set[str] = set()
        self._clock_offset = 0.0  # exchange time minus local time
        self._latest_tick_ts = 0
        self.setups: dict[str, Setup] = {}
        self.prices = PriceBook()  # every instrument the feed sends, for the index drivers
        self.routers = routers if routers is not None else {}  # channel -> gate ("phone", "telegram")
        self.journal = journal
        self.classifier = Classifier()
        self.tracker = PlanTracker(journal, close_min=cfg.session_close_min)
        self.practice = feed.name in PRACTICE_FEEDS
        self.options: OptionDesk | None = None  # set by the controller (it knows the broker login)
        self.risk_per_trade = 0.0

    async def run(self) -> None:
        try:
            self.status = "warming up"
            history = await self.feed.history()
            for n, bar in enumerate(history, start=1):
                self.scanner.handle(bar)
                self.prices.on_bar(bar)
                if n % WARMUP_YIELD_EVERY == 0:
                    await asyncio.sleep(0)
            self.status = "live"
            if self.journal is not None:
                self.journal.write("session", self.exchange_now(), feed=self.feed.name,
                                   symbols=len(self.scanner.symbols), practice=self.practice)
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
        if isinstance(event, Bar):
            self.prices.on_bar(event)
        if isinstance(event, Tick):
            self.prices.on_tick(event)
            if event.symbol in self.scanner.engines:
                self._tick_dirty.add(event.symbol)
            # Only ticks that move exchange time forward set the clock: an illiquid symbol
            # re-sending an old last-trade time must not drag the clock backwards.
            if event.ts >= self._latest_tick_ts:
                self._latest_tick_ts = event.ts
                self._clock_offset = event.ts - time.time()
        for ev in events:
            self._route(ev)

    def _route(self, ev: object) -> None:
        if isinstance(ev, BarClosed):
            b = ev.bar
            if b.tf == 1:
                for outcome in self.tracker.on_bar(b):
                    self.hub.broadcast({"type": "outcome", "outcome": outcome})
            self._tick_dirty.add(b.symbol)
            if b.tf in self.scanner.cfg.timeframes:
                self.hub.broadcast({"type": "bar", "symbol": b.symbol, "tf": b.tf, "bar": bar_dict(b)})
            return
        symbol = _event_symbol(ev)
        if symbol:
            self._structure_dirty.add(symbol)
        alert = alert_for(ev, self.alert_score)
        if alert:
            alert = self._routed(self.classifier.tag(self._with_plan(alert)))
            self.tracker.watch(alert)
            if self.journal is not None:
                self.journal.write("alert", alert["ts"], alert)
            self.alerts.append(alert)
            self.hub.broadcast({"type": "alert", "alert": alert})
            for sink in self.sinks:
                try:
                    sink(alert)
                except Exception:  # a broken notifier must not stop the scanner
                    log.exception("alert sink failed")

    def _with_plan(self, alert: dict[str, Any]) -> dict[str, Any]:
        """A touch alert carries the trade plan when the touched zone is the setup's entry zone."""
        if alert["kind"] != "zone_touched":
            return alert
        engine = self.scanner.engines.get(alert["symbol"])
        if engine is None:
            return alert
        setup = build_setup(engine)
        self.setups[engine.symbol] = setup
        if setup.zone is None or setup.zone.id != alert.get("zone_id") or setup.stop is None:
            return alert
        target = f", target {setup.targets[0]:.2f} (1:{setup.rr:.1f})" if setup.targets and setup.rr else ""
        plan = f"Grade {setup.grade} · stop {setup.stop:.2f}{target}"
        entry = setup.entry if setup.entry is not None else engine.last_price
        first = setup.targets[0] if setup.targets else None
        impact = plan_impact(engine.symbol, entry, setup.stop, first) if entry is not None else []
        if impact:
            plan = f"{plan}\nIndex: {impact_text(impact)}"
        return {**alert, "grade": setup.grade, "plan": plan, "entry": entry, "stop": setup.stop,
                "target": first, "impact": impact}

    def _routed(self, alert: dict[str, Any]) -> dict[str, Any]:
        """Each channel's decision rides on the alert, so every screen can say why it did or did not buzz."""
        route = {name: router.decide(alert).as_dict() for name, router in self.routers.items()}
        return {**alert, "route": route, "practice": self.practice}

    def record(self) -> dict[str, Any]:
        """The live record: every finished plan alert in the journal (or this session without one)."""
        outcomes = self.journal.rows("outcome") if self.journal is not None else self.tracker.results
        return {"record": record(outcomes), "open": self.tracker.pending()}

    async def _wall_clock(self) -> None:
        """Close bars on time for quiet symbols. The clock follows exchange timestamps, so a
        PC clock running fast cannot close a minute early and drop its last ticks."""
        while True:
            await asyncio.sleep(1)
            self.process(Heartbeat(self.exchange_now()))

    def exchange_now(self) -> int:
        return int(time.time() + self._clock_offset)

    async def pump(self) -> None:
        """Throttled pushes: forming candles 4x/second, the market pulse once a second and the
        since-the-open paths every 15 seconds."""
        last_pulse = last_paths = 0.0
        while True:
            await asyncio.sleep(TICK_PUSH_SEC)
            if self.hub.size == 0:
                self._tick_dirty.clear()
                self._structure_dirty.clear()
                continue
            self.flush_dirty()
            now = time.monotonic()
            if now - last_pulse >= PULSE_PUSH_SEC:
                last_pulse = now
                paths = now - last_paths >= PATHS_PUSH_SEC
                if paths:
                    last_paths = now
                self.hub.broadcast(self.pulse_message(with_paths=paths))

    def refresh_setups(self) -> dict[str, Setup]:
        self.setups = {s: build_setup(e) for s, e in self.scanner.engines.items()}
        return self.setups

    def pulse_message(self, with_paths: bool = False) -> dict[str, Any]:
        drivers, places = drivers_snapshot(self.prices)
        body = snapshot(self.scanner, self.refresh_setups(), with_paths)
        watched = self.scanner.engines
        now = self.exchange_now()
        cfg = self.scanner.cfg
        open_now = self._latest_tick_ts > 0 and in_session(int(now), cfg.session_open_min, cfg.session_close_min)
        for t in (*body["tiles"], *body["indices"]):
            last = watched[t["symbol"]].last_ts if t["symbol"] in watched else None
            t["age"] = int(now - last) if last else None
            t["stale"] = bool(open_now and (last is None or now - last > STALE_SEC))
        for t in body["tiles"]:
            t["in_index"] = places.get(t["symbol"], [])
            setup = self.setups.get(t["symbol"])
            if setup is not None and setup.entry is not None and setup.stop is not None:
                first = setup.targets[0] if setup.targets else None
                t["impact"] = plan_impact(t["symbol"], setup.entry, setup.stop, first)
        for t in body["indices"]:
            t["flip"] = flip_map(t["symbol"], self.prices, self.setups)
            d = drivers.get(t["symbol"])
            if d is not None:
                for window in ("day", "15m"):
                    for row in (*d[window]["adding"], *d[window]["dragging"]):
                        row["watched"] = row["symbol"] in watched
            t["drivers"] = d
            t["moves_with"] = [{"index": i, "corr": c} for i, c in moves_with(t["symbol"])]
        stale = sum(1 for t in body["tiles"] if t["stale"])
        return {"type": "pulse", "status": self.status, "error": self.error, "feed_error": self.feed_error,
                "stale": stale, "practice": self.practice, **body}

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
        return {"type": "overview", "status": self.status, "error": self.error,
                "feed_error": self.feed_error, "rows": rows}

    @property
    def feed_error(self) -> str | None:
        """The live socket's latest problem (expired token, network down), if the feed has one."""
        return getattr(self.feed, "last_error", None)

    def meta(self) -> dict[str, Any]:
        cfg = self.scanner.cfg
        return {"feed": self.feed.name, "simulated": self.feed.name == "simulated", "practice": self.practice,
                "status": self.status, "stale_sec": STALE_SEC,
                "error": self.error, "feed_error": self.feed_error, "symbols": self.scanner.symbols,
                "timeframes": list(cfg.timeframes), "alert_score": self.alert_score,
                "weights": cfg.weights.as_dict()}


def _event_symbol(ev: object) -> str | None:
    if isinstance(ev, ZoneEvent):
        return ev.zone.symbol
    if isinstance(ev, (SweepEvent, LevelEvent)):
        return ev.level.symbol
    if isinstance(ev, StructureBreak):
        return ev.symbol
    return None
