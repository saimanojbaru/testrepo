"""Market structure: causal swing pivots and BOS / CHoCH detection.

A pivot at bar ``i`` is only known after ``right`` more bars have closed, so every swing
carries both the bar it occurred on and the bar that confirmed it. Structure breaks only
compare against swings confirmed *before* the breaking bar.
"""

from __future__ import annotations

from collections import deque

from .models import Bar, BreakKind, Direction, StructureBreak, Swing, Trend


class SwingDetector:
    def __init__(self, left: int, right: int) -> None:
        self.left = left
        self.right = right
        self._window: deque[tuple[int, Bar]] = deque(maxlen=left + right + 1)

    def on_bar(self, bar: Bar, idx: int) -> list[Swing]:
        self._window.append((idx, bar))
        if len(self._window) < self._window.maxlen:
            return []
        items = list(self._window)
        mid_idx, mid = items[self.left]
        before = [b for _, b in items[: self.left]]
        after = [b for _, b in items[self.left + 1:]]
        swings: list[Swing] = []
        # Strict on the left, inclusive on the right: of two equal highs only the first pivots.
        if all(mid.high > b.high for b in before) and all(mid.high >= b.high for b in after):
            swings.append(Swing("high", mid.high, mid_idx, mid.start, idx, bar.end))
        if all(mid.low < b.low for b in before) and all(mid.low <= b.low for b in after):
            swings.append(Swing("low", mid.low, mid_idx, mid.start, idx, bar.end))
        return swings


class StructureTracker:
    """Tracks the latest unbroken swing high/low and the prevailing trend.

    A close beyond the reference swing is a break. Breaking in the trend's direction is a
    BOS (continuation); breaking against it is a CHoCH (change of character).
    """

    def __init__(self, symbol: str, tf: int, break_on_close: bool = True) -> None:
        self.symbol = symbol
        self.tf = tf
        self.break_on_close = break_on_close
        self.trend = Trend.NONE
        self._high: Swing | None = None
        self._low: Swing | None = None

    @property
    def reference_high(self) -> Swing | None:
        return self._high

    @property
    def reference_low(self) -> Swing | None:
        return self._low

    def on_swing(self, swing: Swing) -> None:
        if swing.kind == "high":
            self._high = swing
        else:
            self._low = swing

    def on_bar(self, bar: Bar, idx: int) -> list[StructureBreak]:
        breaks: list[StructureBreak] = []
        up_probe = bar.close if self.break_on_close else bar.high
        down_probe = bar.close if self.break_on_close else bar.low
        if self._high is not None and up_probe > self._high.price:
            kind = BreakKind.CHOCH if self.trend is Trend.DOWN else BreakKind.BOS
            breaks.append(StructureBreak(self.symbol, self.tf, Direction.BULL, kind,
                                         self._high.price, self._high, idx, bar.end))
            self.trend = Trend.UP
            self._high = None
        if self._low is not None and down_probe < self._low.price:
            kind = BreakKind.CHOCH if self.trend is Trend.UP else BreakKind.BOS
            breaks.append(StructureBreak(self.symbol, self.tf, Direction.BEAR, kind,
                                         self._low.price, self._low, idx, bar.end))
            self.trend = Trend.DOWN
            self._low = None
        return breaks
