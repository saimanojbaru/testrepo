"""Liquidity pools and sweep detection.

Buy-side liquidity (BSL) rests above swing highs, sell-side (SSL) below swing lows. A
*sweep* pierces the level and closes back inside within ``sweep_window`` bars; staying
beyond the level for longer is a breakout, not a sweep.
"""

from __future__ import annotations

from collections import deque
from dataclasses import replace

from .config import ScannerConfig
from .models import (
    Bar,
    Direction,
    LevelEvent,
    LevelState,
    LiquidityLevel,
    SweepEvent,
    Swing,
)

SWING_SOURCES = ("swing", "EQH", "EQL")


class LiquidityTracker:
    def __init__(self, symbol: str, tf: int, cfg: ScannerConfig) -> None:
        self.symbol = symbol
        self.tf = tf
        self.cfg = cfg
        self._levels: dict[str, LiquidityLevel] = {}
        self._seq = 0
        self.recent_sweeps: deque[SweepEvent] = deque(maxlen=50)
        self.resolved: deque[LiquidityLevel] = deque(maxlen=30)

    def levels(self) -> list[LiquidityLevel]:
        return list(self._levels.values())

    def on_swing(self, swing: Swing, atr: float | None) -> list[LevelEvent]:
        side = "BSL" if swing.kind == "high" else "SSL"
        tol = self.cfg.eq_tolerance_atr * atr if atr else 0.0
        match = self._nearest_swing_level(side, swing.price, tol)
        if match is not None:
            merged_price = max(match.price, swing.price) if side == "BSL" else min(match.price, swing.price)
            merged = replace(
                match,
                price=merged_price,
                count=match.count + 1,
                source="EQH" if side == "BSL" else "EQL",
            )
            self._levels[merged.id] = merged
            return [LevelEvent("updated", merged, swing.confirmed_time)]
        level = LiquidityLevel(
            id=self._next_id(side),
            symbol=self.symbol,
            tf=self.tf,
            side=side,
            source="swing",
            price=swing.price,
            created_time=swing.confirmed_time,
        )
        self._levels[level.id] = level
        return [LevelEvent("created", level, swing.confirmed_time)] + self._prune(side, swing.confirmed_time)

    def set_reference(self, source: str, price: float, ts: int) -> list[LevelEvent]:
        """Install a reference level (PDH, PDL, ORH, ORL), replacing any previous one."""
        events: list[LevelEvent] = []
        for level in [lv for lv in self._levels.values() if lv.source == source]:
            del self._levels[level.id]
            events.append(LevelEvent("removed", level, ts))
        side = "BSL" if source in ("PDH", "ORH") else "SSL"
        level = LiquidityLevel(self._next_id(side), self.symbol, self.tf, side, source, price, ts)
        self._levels[level.id] = level
        events.append(LevelEvent("created", level, ts))
        return events

    def on_bar(self, bar: Bar, idx: int, atr: float | None) -> list[SweepEvent | LevelEvent]:
        pen = self.cfg.sweep_min_penetration_atr * atr if atr else 0.0
        events: list[SweepEvent | LevelEvent] = []
        for level in list(self._levels.values()):
            if level.created_time > bar.start:
                continue  # level was not known when this bar opened
            event = self._advance(level, bar, idx, pen)
            if event is not None:
                events.append(event)
        return events

    def _advance(self, level: LiquidityLevel, bar: Bar, idx: int, pen: float) -> SweepEvent | LevelEvent | None:
        above = level.side == "BSL"
        extreme_now = bar.high if above else bar.low
        closed_back = bar.close < level.price if above else bar.close > level.price
        if level.state is LevelState.ACTIVE:
            pierced = bar.high > level.price + pen if above else bar.low < level.price - pen
            if not pierced:
                return None
            if closed_back:
                return self._resolve_sweep(level, bar, idx, extreme_now)
            if self.cfg.sweep_window == 0:
                return self._resolve_broken(level, bar)
            self._levels[level.id] = replace(level, state=LevelState.PIERCED, pierce_index=idx, extreme=extreme_now)
            return None
        # PIERCED: waiting for a close back inside, or for the window to expire
        prior = level.extreme if level.extreme is not None else extreme_now
        extreme = max(prior, extreme_now) if above else min(prior, extreme_now)
        if closed_back:
            return self._resolve_sweep(level, bar, idx, extreme)
        if level.pierce_index is not None and idx - level.pierce_index >= self.cfg.sweep_window:
            return self._resolve_broken(level, bar)
        self._levels[level.id] = replace(level, extreme=extreme)
        return None

    def _resolve_sweep(self, level: LiquidityLevel, bar: Bar, idx: int, extreme: float) -> SweepEvent:
        done = replace(level, state=LevelState.SWEPT, extreme=extreme, resolved_time=bar.end)
        self._retire(done)
        direction = Direction.BEAR if level.side == "BSL" else Direction.BULL
        event = SweepEvent(done, direction, idx, bar.end, extreme)
        self.recent_sweeps.append(event)
        return event

    def _resolve_broken(self, level: LiquidityLevel, bar: Bar) -> LevelEvent:
        done = replace(level, state=LevelState.BROKEN, resolved_time=bar.end)
        self._retire(done)
        return LevelEvent("broken", done, bar.end)

    def _retire(self, level: LiquidityLevel) -> None:
        self._levels.pop(level.id, None)
        self.resolved.append(level)

    def _nearest_swing_level(self, side: str, price: float, tol: float) -> LiquidityLevel | None:
        candidates = [
            lv for lv in self._levels.values()
            if lv.side == side and lv.source in SWING_SOURCES and lv.state is LevelState.ACTIVE
            and abs(lv.price - price) <= tol
        ]
        return min(candidates, key=lambda lv: abs(lv.price - price)) if candidates else None

    def _prune(self, side: str, ts: int) -> list[LevelEvent]:
        swing_levels = sorted(
            (lv for lv in self._levels.values() if lv.side == side and lv.source in SWING_SOURCES),
            key=lambda lv: lv.created_time,
        )
        excess = len(swing_levels) - self.cfg.max_levels_per_side
        events: list[LevelEvent] = []
        for level in swing_levels[: max(0, excess)]:
            del self._levels[level.id]
            events.append(LevelEvent("removed", level, ts))
        return events

    def _next_id(self, side: str) -> str:
        self._seq += 1
        return f"{self.symbol}:{self.tf}:{side}:{self._seq}"
