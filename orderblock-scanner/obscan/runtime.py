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

from . import __version__
from .board import BoardInputs, build_board
from .calendar import CalendarEvent, corporate_actions, expiring, for_symbol, today
from .chain import OiBaseline
from .config import ScannerConfig
from .control import ControlBook
from .costs import after_costs, instrument_cost_bps, stop_bps
from .drivers import BASKETS, PriceBook, moves_with
from .drivers import snapshot as drivers_snapshot
from .engine import Scanner
from .factors import ContextBook, checklist
from .feeds.base import Feed, FeedEvent
from .flow import ACTIVE_TEST, RVOL_TEST, FlowBook, index_flow, risk_items, stock_rows
from .flow import NOTE as FLOW_NOTE
from .guide import with_plain
from .indices import VIX
from .insights import Setup, build_setup
from .journal import Journal, PlanTracker, day_name, option_record, option_result, record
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
from .options import MAX_SPREAD_PCT, NoPlan, OptionDesk, option_inputs, quote_iv
from .optwatch import FRESH_SEC, WATCH_SEC, OptionWatch
from .priority import Classifier, Router, digest, heavyweight
from .profiles import DEFAULT_PROFILE, ProfileDesk
from .protocol import forward_status
from .pulse import snapshot
from .quality import daily_turnover_cr, jump_text, liquidity, suspect_gaps, trim_jumps
from .review import TRADES_SHOWN, review_payload
from .sectors import is_index
from .serialize import (
    alert_for,
    bar_dict,
    overview_row,
    structure_payload,
)
from .timeutil import fmt_ist, in_session, ist_day
from .tradelog import DayLog, TradeIndex, read_trade_rows
from .volatility import percentile, volatility

log = logging.getLogger(__name__)
HOUR_SEC = 3600
HALF_HOUR_SEC = 1800
TICK_PUSH_SEC = 0.25
PULSE_PUSH_SEC = 1.0
PATHS_PUSH_SEC = 15.0
CLIENT_QUEUE = 2000
WARMUP_YIELD_EVERY = 2000
STALE_SEC = 120  # no price for this long during market hours: the tile says so
GAP_MIN = 3      # a liquid stock skipping this many minutes mid-session points at the feed, not the stock
DIGEST_CHECK_SEC = 30.0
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
        self.flow = FlowBook(cfg.session_open_min, cfg.session_close_min)  # the Flow tab: reads bars, feeds no alert
        self.oi_baseline = OiBaseline()  # first open interest read per contract today, for the Flow tab
        self.routers = routers if routers is not None else {}  # channel -> gate ("phone", "telegram")
        self.journal = journal
        self.instrument = "options"   # what the user trades the plans with: options, futures or cash
        self.trade_value = 500_000.0  # rupees per position, for the cash and futures cost estimates
        self.classifier = Classifier(self.instrument, cfg.session_close_min)
        self.tracker = PlanTracker(journal, close_min=cfg.session_close_min)
        # The risk profile (Settings): its verdict rides on each plan alert and gates only the buzz; its own exit is
        # followed apart from the forward test's. The context book feeds the plan card's factor checklist.
        self.desk = ProfileDesk(DEFAULT_PROFILE, self.instrument, journal, cfg.session_close_min)
        # One desk per profile used, each keeping its own day: switching away and back never resets a profile's caps,
        # and every desk follows its open trades to their exit whichever profile is in use.
        self._desks: dict[str, ProfileDesk] = {DEFAULT_PROFILE: self.desk}
        self._day_restored = False  # today's journal has been read back after the warm-up
        self.context = ContextBook(cfg.session_open_min, cfg.session_close_min)
        # The Board and the Research tab: today's plan rows in memory, the same-minute control on past sessions,
        # and (set by the controller) the index of past days. Fed after each decision; none feeds one.
        self.today = DayLog()
        self.controls = ControlBook(cfg.session_open_min, cfg.session_close_min)
        self.trade_index: TradeIndex | None = None
        self.practice = feed.name in PRACTICE_FEEDS
        self.options: OptionDesk | None = None  # set by the controller (it knows the broker login)
        self.option_watch: OptionWatch | None = None
        self.risk_per_trade = 0.0
        self.max_spread_pct = MAX_SPREAD_PCT  # options wider than this (% of the price) are flagged thin
        self.session_info: dict[str, Any] = {}  # config hash, weights version: written with the session row
        self.gaps: deque[dict[str, Any]] = deque(maxlen=50)
        self.events: tuple[CalendarEvent, ...] = ()  # from Settings: warnings on the day
        self.jumps: list[dict[str, Any]] = []  # stocks whose history was cut at a corporate action
        self.large_gaps: list[dict[str, Any]] = []  # smaller overnight gaps: reported, not cut
        self.turnover: dict[str, float] = {}  # average daily traded value over the warm-up, rupees crore
        self._last_minute: dict[str, int] = {}
        self._option_alerts: dict[tuple[str, int], dict[str, Any]] = {}
        self._option_entries: dict[tuple[str, int], dict[str, Any]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    def set_instrument(self, instrument: str, trade_value: float) -> None:
        self.instrument, self.trade_value = instrument, trade_value
        self.classifier = Classifier(instrument, self.scanner.cfg.session_close_min)
        self._desks = {}  # a profile's costs in R depend on the instrument (set before the session starts)
        self.set_profile(self.desk.profile.key, self.desk.risk_per_trade)

    def set_profile(self, key: str, risk_per_trade: float = 0.0) -> None:
        """Use a risk profile. Each keeps its own day: switching away and back never resets its caps. One first used
        mid-session takes up its day (trades taken, closed R, open trades) from today's journal."""
        desk = self._desks.get(key)
        if desk is None:
            desk = ProfileDesk(key, self.instrument, self.journal, self.scanner.cfg.session_close_min, risk_per_trade)
            if self._day_restored and self.journal is not None:
                now = int(self.exchange_now())
                desk.restore(self.journal.read(day_name(now)), now)
            self._desks[key] = desk
        desk.risk_per_trade = risk_per_trade
        if desk is not self.desk:
            desk.take_crowd(self.desk)  # the grade-A plans seen so far are the market's, not the profile's
        self.desk = desk

    async def run(self) -> None:
        try:
            self.status = "warming up"
            day = ist_day(int(self.exchange_now()))
            actions = corporate_actions(self.events, self.scanner.symbols, day)
            history, self.jumps = trim_jumps(await self.feed.history(), actions)
            self.large_gaps = suspect_gaps(history)
            self.turnover = daily_turnover_cr(history, today=day)
            for jump in self.jumps:
                log.warning("warm-up: %s", jump_text(jump))
            for gap in self.large_gaps:
                log.warning("warm-up: %s", gap["text"])
            for n, bar in enumerate(history, start=1):
                self.scanner.handle(bar)
                self.prices.on_bar(bar)
                self.flow.on_bar(bar)
                self.context.on_bar(bar)
                self.controls.on_bar(bar)
                if n % WARMUP_YIELD_EVERY == 0:
                    await asyncio.sleep(0)
            if self.journal is not None:  # after a restart: today's plan rows so far, for the Board
                path = self.journal.folder / f"{day_name(self.exchange_now())}.jsonl"
                self.today.load(await asyncio.to_thread(read_trade_rows, path))
                # and the risk profile's day: its trades taken, closed R and open trades (its caps survive a restart)
                rows = await asyncio.to_thread(self.journal.read, day_name(self.exchange_now()))
                self._desks = {self.desk.profile.key: self.desk}
                self.desk.restore(rows, int(self.exchange_now()))
            self._day_restored = True
            self.status = "live"
            if self.journal is not None:
                self.journal.write("session", self.exchange_now(), feed=self.feed.name,
                                   symbols=len(self.scanner.symbols), practice=self.practice,
                                   instrument=self.instrument, **self.session_info)
            loops = [asyncio.create_task(self._digests())]
            if self.feed.needs_wall_clock:
                loops.append(asyncio.create_task(self._wall_clock()))
            if self.option_watch is not None:
                loops.append(asyncio.create_task(self._watch_options()))
            try:
                async for event in self.feed.stream():
                    self.process(event)
            finally:
                for task in loops:
                    task.cancel()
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
                self._check_gap(b)
                self.flow.on_bar(b)
                self.context.on_bar(b)
                self.controls.on_bar(b)
                for desk in list(self._desks.values()):  # every profile used follows its own open trades
                    desk.on_bar(b)
                    desk.expire(b.start, self._last_price)
                # A plan ends on its own stock's bars; one whose last bar never came is closed by the clock
                # once any later minute closes, so nothing is held into the 15:30 settlement (F-80).
                for outcome in [*self.tracker.on_bar(b), *self.tracker.expire(b.start, self._last_price)]:
                    self.today.add("outcome", outcome)
                    self.hub.broadcast({"type": "outcome", "outcome": outcome})
                    alert = self._option_alerts.pop((outcome["symbol"], outcome["alert_ts"]), None)
                    if alert is not None:
                        spot = b.close if outcome["symbol"] == b.symbol else outcome["exit_price"]
                        self._spawn(self._option_exit(alert, outcome, spot))
            self._tick_dirty.add(b.symbol)
            if b.tf in self.scanner.cfg.timeframes:
                self.hub.broadcast({"type": "bar", "symbol": b.symbol, "tf": b.tf, "bar": bar_dict(b)})
            return
        symbol = _event_symbol(ev)
        if symbol:
            self._structure_dirty.add(symbol)
        alert = alert_for(ev, self.alert_score)
        if alert:
            alert = self._routed(self._judged(self.classifier.tag(self._with_plan(alert))))
            self.tracker.watch(alert)
            if alert.get("option") and alert.get("plan") and self.option_watch is not None:
                self._option_alerts[(alert["symbol"], int(alert["ts"]))] = alert
                self._spawn(self._option_entry(alert))
            self._deliver(alert)
            if alert.get("plan"):
                self.today.add("alert", alert)
                self._control(alert)

    def _last_price(self, symbol: str) -> float | None:
        engine = self.scanner.engines.get(symbol)
        return engine.last_price if engine is not None else None

    def _deliver(self, alert: dict[str, Any]) -> None:
        if self.journal is not None:
            self.journal.write("alert", alert["ts"], alert)
        self.alerts.append(alert)
        self.hub.broadcast({"type": "alert", "alert": with_plain(alert)})
        for sink in self.sinks:
            try:
                sink(alert)
            except Exception:  # a broken notifier must not stop the scanner
                log.exception("alert sink failed")

    def _check_gap(self, bar: Bar) -> None:
        """Remember minutes a stock skipped mid-session (a dropped feed looks like this)."""
        last = self._last_minute.get(bar.symbol)
        self._last_minute[bar.symbol] = bar.start
        if last is None or ist_day(last) != ist_day(bar.start) or is_index(bar.symbol):
            return
        missing = (bar.start - last) // 60 - 1
        if missing >= GAP_MIN:
            self.gaps.append({"symbol": bar.symbol, "from": last + 60, "to": bar.start, "minutes": int(missing)})

    def _spawn(self, coro: Any) -> None:
        """Start background work when an event loop runs (tests drive ``process`` without one)."""
        try:
            task = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            coro.close()
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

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
        target = f", target {setup.target:.2f} (2R, as tested)" if setup.target is not None else ""
        level = f"; next level {setup.targets[0]:.2f} (1:{setup.rr:.1f})" if setup.targets and setup.rr else ""
        plan = f"Grade {setup.grade} · stop {setup.stop:.2f}{target}{level}"
        entry = setup.entry if setup.entry is not None else engine.last_price
        impact = plan_impact(engine.symbol, entry, setup.stop, setup.target) if entry is not None else []
        if impact:
            plan = f"{plan}\nIndex (est., all else unchanged): {impact_text(impact)}"
        events = for_symbol(today(alert["ts"], self.events)["events"], engine.symbol, self.scanner.symbols)
        if events:
            plan = f"{plan}\nEvent today: {'; '.join(events)} (the backtest never saw events)"
        direction = setup.zone.direction.value
        option = self.option_watch.cached(engine.symbol, direction) if self.option_watch is not None else None
        costs = after_costs(setup.grade, entry, setup.stop, self.trade_value, option) if entry else None
        return {**alert, "grade": setup.grade, "plan": plan, "entry": entry, "stop": setup.stop,
                "target": setup.target, "levels": list(setup.targets), "impact": impact, "direction": direction,
                "checks": {c.key: c.ok for c in setup.checks},
                "risk_bps": round(stop_bps(entry, setup.stop), 1) if entry else None,
                "costs": costs, "option": option, "events": events}

    def _judged(self, alert: dict[str, Any]) -> dict[str, Any]:
        """A plan alert with the profile's verdict, and for grade A the factor checklist. Reads only."""
        if not alert.get("plan"):
            return alert
        crowd = self.desk.crowd(int(alert["ts"]))
        judged = self.desk.judge(alert)
        if alert.get("grade") != "A":
            return judged
        return {**judged, "checklist": checklist(alert, self._facts(alert, crowd), self.instrument)}

    def _facts(self, alert: dict[str, Any], crowd: int) -> dict[str, Any]:
        symbol = str(alert["symbol"])
        facts: dict[str, Any] = self.context.facts(symbol, int(alert["ts"]), alert.get("direction") == "bull")
        prev_vix = self.prices.prev.get(VIX.symbol)
        return {**facts, "crowd": crowd, "vix_pct": percentile(prev_vix) / 100 if prev_vix else None,
                "heavy": heavyweight(symbol) is not None}

    def _routed(self, alert: dict[str, Any]) -> dict[str, Any]:
        """Each channel's decision rides on the alert, so every screen can say why it did or did not buzz."""
        route = {name: router.decide(alert).as_dict() for name, router in self.routers.items()}
        return {**alert, "route": route, "practice": self.practice}

    def record(self) -> dict[str, Any]:
        """The live record: every finished plan alert in the journal (or this session without one),
        the option results beside it, and the forward test's verdict for the user's instrument."""
        if self.journal is not None:
            outcomes, options = self.journal.rows("outcome"), self.journal.rows("option_outcome")
        else:
            outcomes, options = self.tracker.results, []
        real = [r for r in options if not r.get("practice")]
        # Practice rows (simulated prices) and real rows never mix: show the ones of this session's kind.
        mine = [o for o in outcomes if bool(o.get("practice")) == self.practice]
        cost = instrument_cost_bps(self.instrument, self.trade_value)
        status = forward_status(options, outcomes, self.instrument, cost)
        return {"record": record(mine), "practice": self.practice, "other_kind": len(outcomes) - len(mine),
                "options": option_record(real), "practice_options": len(options) - len(real),
                "open": self.tracker.pending(), "protocol": status.as_dict(), "instrument": self.instrument}

    # ----- option watch: priced plans, and the option side of every plan alert ----------------------------
    async def _watch_options(self) -> None:
        assert self.option_watch is not None
        while True:
            try:
                setups = self.refresh_setups()
                inputs = []
                for symbol in self.option_watch.candidates(setups, is_index):
                    try:
                        inputs.append(option_inputs(self.scanner.engines[symbol]))
                    except NoPlan:
                        continue
                if inputs:
                    await asyncio.to_thread(self.option_watch.price_many, inputs, set(self.scanner.symbols))
            except asyncio.CancelledError:
                raise
            except Exception:  # pricing is an add-on: never let it stop the scanner
                log.exception("option watch failed")
            await asyncio.sleep(WATCH_SEC)

    async def _option_entry(self, alert: dict[str, Any]) -> None:
        assert self.option_watch is not None
        spot = float(alert.get("entry") or 0)
        q = await asyncio.to_thread(self.option_watch.quote, alert["option"], alert["symbol"], spot)
        if q is None:
            return
        key = (alert["symbol"], int(alert["ts"]))
        # Implied volatility at this quote, for the Research tab (the stock's price now, else the plan's entry).
        q = {**q, "iv": quote_iv(alert["option"], q, self._last_price(key[0]) or spot, q["at"])}
        self._option_entries[key] = q
        row = {"alert_ts": key[1], "symbol": key[0], "grade": alert.get("grade"), "key": alert["option"]["key"],
               **q, "practice": alert["option"].get("practice", False)}
        self.today.add("option_entry", row)
        if self.journal is not None:
            self.journal.write("option_entry", q["at"], row)

    async def _option_exit(self, alert: dict[str, Any], outcome: dict[str, Any], spot: float | None) -> None:
        assert self.option_watch is not None
        key = (alert["symbol"], int(alert["ts"]))
        entry = self._option_entries.pop(key, None)
        q = await asyncio.to_thread(self.option_watch.quote, alert["option"], alert["symbol"], spot) if spot else None
        exit_iv = quote_iv(alert["option"], q, float(spot), q["at"]) if q and spot else None
        row = option_result(alert, entry or {}, q and q.get("bid"), q and q.get("spread"), outcome, exit_iv)
        self.today.add("option_outcome", row)
        if self.journal is not None:
            self.journal.write("option_outcome", int(outcome["exit_ts"]), row)
        self.hub.broadcast({"type": "option_outcome", "outcome": row})

    def _control(self, alert: dict[str, Any]) -> None:
        """The same trade at the same minute on past sessions, journalled beside the plan (Research tab)."""
        try:
            row = self.controls.control(alert)
        except Exception:  # research only: never let it touch the scanner
            log.exception("control trade failed")
            return
        if row is None:
            return
        self.today.add("control", row)
        if self.journal is not None:
            self.journal.write("control", int(alert["ts"]), row)

    # ----- digest: alerts held back by a cooldown or a cap, pushed on the user's schedule ------------------
    async def _digests(self) -> None:
        while True:
            await asyncio.sleep(DIGEST_CHECK_SEC)
            self.push_digests()

    def push_digests(self) -> list[dict[str, Any]]:
        now = self.exchange_now()
        sent = []
        for channel, router in self.routers.items():
            held = router.digest_due(now)
            if not held:
                continue
            alert = {"kind": "digest", "tier": "digest", "symbol": "", "ts": now, "time": fmt_ist(now),
                     "title": f"Digest: {len(held)} alert(s) held back", "text": digest(held),
                     "why": f"every {router.prefs.digest_min} min", "count": len(held),
                     "route": {channel: {"send": True, "reason": "scheduled digest"}}, "practice": self.practice}
            self._deliver(alert)
            sent.append(alert)
        return sent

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
        open_now = self._market_open(now)
        cal = today(now, self.events)
        for t in (*body["tiles"], *body["indices"]):
            last = watched[t["symbol"]].last_ts if t["symbol"] in watched else None
            t["age"] = int(now - last) if last else None
            t["stale"] = bool(open_now and (last is None or now - last > STALE_SEC))
            t["events"] = for_symbol(cal["events"], t["symbol"], self.scanner.symbols)
            t["expiry_today"] = expiring(t["symbol"], cal["expiries"], is_index(t["symbol"]))
        for t in body["tiles"]:
            t["in_index"] = places.get(t["symbol"], [])
            t["liquidity"] = liquidity(self.turnover.get(t["symbol"]), t.get("price"))
            setup = self.setups.get(t["symbol"])
            if setup is not None and setup.entry is not None and setup.stop is not None:
                t["impact"] = plan_impact(t["symbol"], setup.entry, setup.stop, setup.target)
                side = setup.zone.direction.value if setup.zone is not None else None
                opt = self.option_watch.cached(t["symbol"], side) if self.option_watch is not None else None
                t["opt"] = opt
                t["costs"] = after_costs(setup.grade, setup.entry, setup.stop, self.trade_value, opt)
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
                "stale": stale, "practice": self.practice, "instrument": self.instrument, "calendar": cal, **body}

    def _market_open(self, now: float) -> bool:
        cfg = self.scanner.cfg
        return self._latest_tick_ts > 0 and in_session(int(now), cfg.session_open_min, cfg.session_close_min)

    def stale_symbols(self) -> list[str]:
        """Watched symbols without a price for ``STALE_SEC`` while the market is open."""
        now = self.exchange_now()
        if not self._market_open(now):
            return []
        return [s for s, e in self.scanner.engines.items() if e.last_ts is None or now - e.last_ts > STALE_SEC]

    def fresh_options(self) -> dict[str, dict[str, Any]]:
        """The option watch's priced contracts that are recent enough to put on an alert."""
        watch = self.option_watch
        if watch is None:
            return {}
        now = watch.clock()
        return {s: o for s, o in watch.cache.items() if now - o["at"] <= FRESH_SEC}

    def flow_message(self) -> dict[str, Any]:
        """The Flow tab: stocks, each index's flow, the volatility line and the risk strip. Reads only:
        nothing here goes back into an alert, a tier or the journal."""
        engines = self.scanner.engines
        indices = {i: d for i in BASKETS if (d := index_flow(self.prices, self.flow, i)) and d["coverage"] > 0}
        nifty = engines.get("NIFTY")
        session = nifty.session if nifty is not None else None
        prev = nifty.prev_close if nifty is not None else None
        range_now = ((session.high, session.low, prev)
                     if session is not None and prev and session.high != float("-inf") else None)
        vol = volatility(self.prices, range_now)
        health = self.health()
        risk = risk_items(self.stale_symbols(), health["gaps_last_30m"], health["cuts_today"],
                          self.fresh_options(), vol)
        core = sorted({s for router in self.routers.values() for s in router.prefs.core})
        return {"type": "flow", "status": self.status, "practice": self.practice, "ts": self.exchange_now(),
                "stocks": stock_rows(engines, self.flow, self.prices), "indices": indices, "core": core,
                "volatility": vol, "risk": risk, "note": FLOW_NOTE, "active_test": ACTIVE_TEST,
                "rvol_test": RVOL_TEST}

    def board_message(self) -> dict[str, Any]:
        """The Board tab: today's plan touches and the setups near their zones, classed and timed. Reads only."""
        cfg = self.scanner.cfg
        setups = self.refresh_setups()
        quotes: dict[str, dict[str, Any]] = {}
        if self.option_watch is not None:
            for symbol, s in setups.items():
                if s.zone is not None and (o := self.option_watch.cached(symbol, s.zone.direction.value)):
                    quotes[symbol] = o
        return build_board(BoardInputs(
            now=self.exchange_now(), setups=setups, trades=self.today.trades(),
            open_keys=frozenset(self.tracker.open_keys()), quotes=quotes, instrument=self.instrument,
            trade_value=self.trade_value, open_min=cfg.session_open_min, close_min=cfg.session_close_min,
            practice=self.practice))

    def research_today(self) -> list[dict[str, Any]]:
        """Today's plan trades from the day log, or none while it still holds an earlier day (the index has it)."""
        return self.today.trades() if self.today.day == ist_day(self.exchange_now()) else []

    def review_work(self, limit: int | None = TRADES_SHOWN) -> Callable[[], dict[str, Any]]:
        """The Research tab, as work for a worker thread. Today's trades and the settings are copied here, on
        the loop; the returned function reads past days from the trade index (a first read parses each journal
        day once) and builds the slices, both off the loop. Reads only."""
        index = self.trade_index
        today = day_name(self.exchange_now())
        todays = self.research_today()
        instrument, trade_value, practice = self.instrument, self.trade_value, self.practice

        def work() -> dict[str, Any]:
            past = index.trades(today) if index is not None else []
            return review_payload([*past, *todays], instrument, trade_value, practice, limit)

        return work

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

    def health(self) -> dict[str, Any]:
        """Feed and clock facts for the status bar and ``/api/health``."""
        now = self.exchange_now()
        recent = [g for g in self.gaps if now - g["to"] < HOUR_SEC]
        cache = getattr(self.feed, "history_cache", None)
        day = ist_day(int(now))
        return {"clock_skew_sec": round(self._clock_offset, 1) if self._latest_tick_ts else None,
                "gaps_last_hour": len(recent), "gaps": list(self.gaps)[-5:],
                "gaps_last_30m": sum(1 for g in recent if now - g["to"] < HALF_HOUR_SEC),
                "cuts_today": sum(1 for j in self.jumps if ist_day(int(j["at"])) == day),
                "price_jumps": [jump_text(j) for j in self.jumps],
                "large_gaps": [g["text"] for g in self.large_gaps],
                "history_cache": cache.stats() if cache is not None else None,
                "option_watch": None if self.option_watch is None else {
                    "priced": len(self.option_watch.cache), "errors": dict(list(self.option_watch.errors.items())[:5]),
                    "practice": self.option_watch.practice}}

    def meta(self) -> dict[str, Any]:
        cfg = self.scanner.cfg
        return {"version": __version__, "feed": self.feed.name, "simulated": self.feed.name == "simulated",
                "practice": self.practice,
                "status": self.status, "stale_sec": STALE_SEC, "instrument": self.instrument,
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
