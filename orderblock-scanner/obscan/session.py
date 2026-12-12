"""Today's session for one symbol: open, high, low, VWAP and the path since the open.

Fed with closed in-session 1-minute bars (the same bars every detector sees), so the numbers
are identical live and in replay. ``live_*`` helpers fold in the still-forming minute.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import Bar
from .timeutil import ist_day, ist_seconds_of_day


@dataclass(frozen=True, slots=True)
class DayRollover:
    """Returned when a bar starts a new day: the finished day's range."""

    high: float
    low: float
    close: float


@dataclass(slots=True)
class SessionStats:
    open_min: int
    day: int | None = None
    open: float | None = None
    high: float = float("-inf")
    low: float = float("inf")
    close: float | None = None
    prev_close: float | None = None
    _pv: float = 0.0
    _vol: float = 0.0
    path: list[tuple[int, float]] = field(default_factory=list)  # (minute since open, close)

    def on_bar(self, bar: Bar) -> DayRollover | None:
        """Add one closed 1-minute bar. Returns the previous day's range when the day changes."""
        rolled = None
        day = ist_day(bar.start)
        if day != self.day:
            if self.day is not None and self.close is not None:
                rolled = DayRollover(self.high, self.low, self.close)
                self.prev_close = self.close
            self.day = day
            self.open, self.high, self.low = bar.open, bar.high, bar.low
            self._pv = self._vol = 0.0
            self.path = []
        self.high = max(self.high, bar.high)
        self.low = min(self.low, bar.low)
        self.close = bar.close
        if bar.volume > 0:
            self._pv += (bar.high + bar.low + bar.close) / 3 * bar.volume
            self._vol += bar.volume
        self.path.append((self.minute_of(bar.start), bar.close))
        return rolled

    def minute_of(self, ts: int) -> int:
        return (ist_seconds_of_day(ts) - self.open_min * 60) // 60

    def vwap(self, forming: Bar | None = None) -> float | None:
        """Volume-weighted average price of today's session; None for volume-less series (indices)."""
        pv, vol = self._pv, self._vol
        if forming is not None and self._same_day(forming) and forming.volume > 0:
            pv += (forming.high + forming.low + forming.close) / 3 * forming.volume
            vol += forming.volume
        return pv / vol if vol > 0 else None

    def day_open(self, forming: Bar | None = None) -> float | None:
        if forming is not None and not self._same_day(forming):
            return forming.open  # first minute of a new day is still forming
        return self.open

    def change_from_open(self, price: float | None, forming: Bar | None = None) -> float | None:
        base = self.day_open(forming)
        if price is None or not base:
            return None
        return (price - base) / base * 100

    def path_pct(self, step: int = 1) -> list[tuple[int, float]]:
        """Closes as % from today's open, every ``step``-th minute (the last point always kept)."""
        if not self.open or not self.path:
            return []
        picked = self.path[::step]
        if picked[-1] is not self.path[-1]:
            picked.append(self.path[-1])
        return [(m, round((c - self.open) / self.open * 100, 3)) for m, c in picked]

    def _same_day(self, bar: Bar) -> bool:
        return self.day is None or ist_day(bar.start) == self.day
