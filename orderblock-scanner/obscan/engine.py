"""Streaming engine: one SymbolEngine per instrument, one TimeframeEngine per timeframe.

Data flows one way: ticks -> 1m bars -> higher-timeframe bars -> detectors. Every
detector reads only bars that have already closed, which is what makes the output
identical live and in replay (see tests/test_causality.py).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable

from .bars import BarHistory, Resampler, TickAggregator, combine
from .config import ScannerConfig
from .indicators import Atr
from .liquidity import LiquidityTracker
from .models import (
    Bar,
    BarClosed,
    Heartbeat,
    StructureBreak,
    Tick,
    Trend,
    Zone,
)
from .orderblocks import build_order_block
from .session import SessionStats
from .structure import StructureTracker, SwingDetector
from .timeutil import in_session, ist_day, ist_seconds_of_day, session_open_ts
from .zones import ZoneBook

Event = object  # BarClosed | ZoneEvent | LevelEvent | SweepEvent | StructureBreak


class TimeframeEngine:
    def __init__(self, symbol: str, tf: int, cfg: ScannerConfig) -> None:
        self.symbol = symbol
        self.tf = tf
        self.cfg = cfg
        self.history = BarHistory(cfg.bar_history)
        self.atr = Atr(cfg.atr_period)
        self._swings = SwingDetector(cfg.swing_left, cfg.swing_right)
        self.structure = StructureTracker(symbol, tf, cfg.break_on_close)
        self.liquidity = LiquidityTracker(symbol, tf, cfg)
        self.breaks: deque[StructureBreak] = deque(maxlen=60)

    @property
    def trend(self) -> Trend:
        return self.structure.trend

    def on_bar(self, bar: Bar, htf_trend: Trend | None) -> tuple[list[Event], list[Zone]]:
        """Process one closed bar. Returns (events, newly built zones)."""
        prev_atr = self.atr.value
        idx = self.history.append(bar)
        self.atr.update(bar)
        events: list[Event] = list(self.liquidity.on_bar(bar, idx, prev_atr))
        zones: list[Zone] = []
        for brk in self.structure.on_bar(bar, idx):
            self.breaks.append(brk)
            events.append(brk)
            if not self.atr.ready:
                continue
            zone = build_order_block(brk, self.history, prev_atr, self.cfg,
                                     self.liquidity.recent_sweeps, htf_trend)
            if zone is not None:
                zones.append(zone)
        # Pivots confirmed by this bar only affect *later* bars.
        for swing in self._swings.on_bar(bar, idx):
            self.structure.on_swing(swing)
            events.extend(self.liquidity.on_swing(swing, self.atr.value))
        return events, zones


class SymbolEngine:
    def __init__(self, symbol: str, cfg: ScannerConfig) -> None:
        self.symbol = symbol
        self.cfg = cfg
        self.aggregator = TickAggregator(symbol, cfg.session_open_min, cfg.session_close_min)
        self.resamplers = {tf: Resampler(symbol, tf, cfg.session_open_min, cfg.session_close_min)
                           for tf in cfg.timeframes}
        self.frames = {tf: TimeframeEngine(symbol, tf, cfg) for tf in cfg.timeframes}
        self.zones = ZoneBook(cfg)
        self.last_price: float | None = None
        self.last_ts: int | None = None
        self._exchange_prev: tuple[int, float] | None = None  # (IST day, previous close) as the feed sent it
        self.session = SessionStats(cfg.session_open_min)
        self._or_high = float("-inf")
        self._or_low = float("inf")
        self._or_done = False

    # ----- inputs -------------------------------------------------------------------
    def on_tick(self, tick: Tick) -> list[Event]:
        events: list[Event] = []
        for bar in self.aggregator.on_tick(tick):
            events.extend(self.on_bar_1m(bar))
        if self.last_ts is None or tick.ts >= self.last_ts:
            self.last_price = tick.price
            self.last_ts = tick.ts
        if tick.prev_close:
            self._exchange_prev = (ist_day(tick.ts), tick.prev_close)
        return events

    def on_bar_1m(self, bar: Bar) -> list[Event]:
        if bar.tf != 1:
            raise ValueError(f"SymbolEngine expects 1-minute bars, got {bar.tf}m")
        if not in_session(bar.start, self.cfg.session_open_min, self.cfg.session_close_min):
            return []  # pre-open / post-close prints are not part of the session structure
        events: list[Event] = [BarClosed(bar)]
        events.extend(self.zones.on_bar(bar))
        events.extend(self._session_levels(bar))
        closed = {tf: self.resamplers[tf].on_bar(bar) for tf in self.cfg.timeframes}
        events.extend(self._process_closed(closed))
        if self.last_ts is None or bar.end >= self.last_ts:
            self.last_price = bar.close
            self.last_ts = bar.end
        return events

    def flush(self, now: int) -> list[Event]:
        grace = self.cfg.flush_grace_sec
        events: list[Event] = []
        for bar in self.aggregator.flush(now, grace):
            events.extend(self.on_bar_1m(bar))
        closed = {tf: self.resamplers[tf].flush(now, grace) for tf in self.cfg.timeframes}
        events.extend(self._process_closed(closed))
        return events

    # ----- queries ------------------------------------------------------------------
    def trend(self, tf: int) -> Trend:
        return self.frames[tf].trend

    def htf_trend(self, tf: int) -> Trend | None:
        higher = [t for t in self.cfg.timeframes if t > tf]
        return self.frames[higher[0]].trend if higher else None

    def forming(self, tf: int) -> Bar | None:
        return combine(self.resamplers[tf].partial(), self.aggregator.current(), tf, self.cfg.session_open_min)

    @property
    def prev_close(self) -> float | None:
        """The previous session's close, the base of the day's change. Live, the exchange's figure as the
        feed sends it on ticks (what NSE and the broker apps show); replays and backtests have no ticks, so
        there it is the previous session's last 1-minute close. The two differ: NSE sets the official
        close after the last trade, up to 54 basis points away on a stock on 22 Dec 2026 and 46 points
        on NIFTY on 14 Dec (README, "Checked against NSE's own record"). Information only: no grade, tier
        or plan reads it."""
        if self._exchange_prev is not None and self.last_ts is not None \
                and self._exchange_prev[0] == ist_day(self.last_ts):
            return self._exchange_prev[1]
        return self.session.prev_close

    def change_pct(self) -> float | None:
        if self.last_price is None or not self.prev_close:
            return None
        return (self.last_price - self.prev_close) / self.prev_close * 100

    def forming_1m(self) -> Bar | None:
        return self.aggregator.current()

    # ----- internals ----------------------------------------------------------------
    def _process_closed(self, closed: dict[int, list[Bar]]) -> list[Event]:
        events: list[Event] = []
        # Higher timeframes first, so a lower timeframe closing at the same instant sees
        # the freshest *closed* higher-timeframe trend.
        for tf in sorted(closed, reverse=True):
            frame = self.frames[tf]
            for bar in closed[tf]:
                if tf != 1:
                    events.append(BarClosed(bar))
                frame_events, zones = frame.on_bar(bar, self.htf_trend(tf))
                events.extend(frame_events)
                for zone in zones:
                    events.extend(self.zones.add(zone))
        return events

    def _session_levels(self, bar: Bar) -> list[Event]:
        events: list[Event] = []
        new_day = self.session.day != ist_day(bar.start)
        rolled = self.session.on_bar(bar)
        if new_day:
            if rolled is not None:
                open_ts = session_open_ts(bar.start, self.cfg.session_open_min)
                for frame in self.frames.values():
                    events.extend(frame.liquidity.set_reference("PDH", rolled.high, open_ts))
                    events.extend(frame.liquidity.set_reference("PDL", rolled.low, open_ts))
            self._or_high, self._or_low = float("-inf"), float("inf")
            self._or_done = False
        or_end_sec = (self.cfg.session_open_min + self.cfg.opening_range_min) * 60
        if not self._or_done and ist_seconds_of_day(bar.start) < or_end_sec:
            self._or_high = max(self._or_high, bar.high)
            self._or_low = min(self._or_low, bar.low)
            if ist_seconds_of_day(bar.end) >= or_end_sec:
                self._or_done = True
                for frame in self.frames.values():
                    events.extend(frame.liquidity.set_reference("ORH", self._or_high, bar.end))
                    events.extend(frame.liquidity.set_reference("ORL", self._or_low, bar.end))
        return events


class Scanner:
    """Routes feed events to per-symbol engines."""

    def __init__(self, symbols: Iterable[str], cfg: ScannerConfig | None = None) -> None:
        self.cfg = cfg or ScannerConfig()
        self.engines = {s: SymbolEngine(s, self.cfg) for s in symbols}

    @property
    def symbols(self) -> list[str]:
        return list(self.engines)

    def handle(self, event: Tick | Bar | Heartbeat) -> list[Event]:
        if isinstance(event, Heartbeat):
            out: list[Event] = []
            for engine in self.engines.values():
                out.extend(engine.flush(event.ts))
            return out
        engine = self.engines.get(event.symbol)
        if engine is None:
            return []
        if isinstance(event, Tick):
            return engine.on_tick(event)
        return engine.on_bar_1m(event)
