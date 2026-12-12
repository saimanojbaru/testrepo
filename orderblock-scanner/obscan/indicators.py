"""Incremental indicators: O(1) per bar, never recomputed over history."""

from __future__ import annotations

from .models import Bar


class Atr:
    """Wilder's ATR. Until ``period`` bars exist it reports the simple mean of true ranges."""

    def __init__(self, period: int) -> None:
        self.period = period
        self._prev_close: float | None = None
        self._value: float | None = None
        self._n = 0
        self._sum = 0.0

    @property
    def value(self) -> float | None:
        return self._value

    @property
    def ready(self) -> bool:
        return self._n >= self.period

    def update(self, bar: Bar) -> float:
        if self._prev_close is None:
            tr = bar.high - bar.low
        else:
            tr = max(bar.high - bar.low, abs(bar.high - self._prev_close), abs(bar.low - self._prev_close))
        self._n += 1
        if self._n <= self.period:
            self._sum += tr
            self._value = self._sum / self._n
        else:
            assert self._value is not None
            self._value = (self._value * (self.period - 1) + tr) / self.period
        self._prev_close = bar.close
        return self._value
