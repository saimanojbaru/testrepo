"""Bar construction: ticks -> 1-minute bars -> higher timeframes, all strictly causal.

A bar is emitted only once it is closed. Higher-timeframe bars are emitted when their
last minute closes, never while forming, so nothing downstream can repaint.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace

from .models import Bar, Tick
from .timeutil import bucket_start, in_session, ist_day, session_close_ts


def estimate_split(open_: float, high: float, low: float, close: float, volume: float) -> tuple[float, float]:
    """Estimate (buy, sell) volume for a bar without tick data using close location.

    A close at the high counts as all buying, at the low all selling, mid-range 50/50.
    This is a proxy, not true aggressor delta.
    """
    if volume <= 0:
        return 0.0, 0.0
    rng = high - low
    if rng <= 0:
        return volume / 2, volume / 2
    clv = ((close - low) - (high - close)) / rng
    buy = volume * (1 + clv) / 2
    return buy, volume - buy


def bar_from_ohlcv(
    symbol: str, start: int, tf: int, o: float, h: float, low: float, c: float, v: float, oi: float | None = None
) -> Bar:
    buy, sell = estimate_split(o, h, low, c, v)
    return Bar(symbol, start, tf, o, h, low, c, v, buy, sell, oi)


@dataclass(slots=True)
class _Builder:
    """Private, short-lived accumulator for the bar currently forming."""

    start: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    buy: float = 0.0
    sell: float = 0.0
    oi: float | None = None

    def to_bar(self, symbol: str, tf: int) -> Bar:
        return Bar(symbol, self.start, tf, self.open, self.high, self.low, self.close,
                   self.volume, self.buy, self.sell, self.oi)


class TickAggregator:
    """Builds 1-minute bars from ticks and classifies each tick's aggressor side.

    Side: quote rule when bid/ask are present (trade at ask = buy), otherwise tick rule
    (uptick = buy, downtick = sell, unchanged = previous side).
    """

    def __init__(self, symbol: str, open_min: int, close_min: int) -> None:
        self.symbol = symbol
        self._open_min = open_min
        self._close_min = close_min
        self._cur: _Builder | None = None
        self._last_closed_start: int | None = None
        self._last_cum: float | None = None
        self._cum_day: int | None = None
        self._last_price: float | None = None
        self._last_side = 0

    def on_tick(self, tick: Tick) -> list[Bar]:
        if not in_session(tick.ts, self._open_min, self._close_min):
            return []
        start = bucket_start(tick.ts, 1, self._open_min)
        if self._last_closed_start is not None and start <= self._last_closed_start:
            return []  # late tick for a bar that is already closed: never rewrite history
        closed: list[Bar] = []
        if self._cur is not None and start > self._cur.start:
            closed.append(self._close_current())
        volume = self._volume(tick)
        side = self._side(tick)
        if self._cur is None:
            self._cur = _Builder(start, tick.price, tick.price, tick.price, tick.price)
        cur = self._cur
        cur.high = max(cur.high, tick.price)
        cur.low = min(cur.low, tick.price)
        cur.close = tick.price
        cur.volume += volume
        if side > 0:
            cur.buy += volume
        elif side < 0:
            cur.sell += volume
        else:
            cur.buy += volume / 2
            cur.sell += volume / 2
        if tick.oi is not None:
            cur.oi = tick.oi
        return closed

    def flush(self, now: int, grace: int) -> list[Bar]:
        """Close the forming bar once the clock has passed its end (plus grace)."""
        if self._cur is not None and now >= self._cur.start + 60 + grace:
            return [self._close_current()]
        return []

    def current(self) -> Bar | None:
        return self._cur.to_bar(self.symbol, 1) if self._cur else None

    def _close_current(self) -> Bar:
        assert self._cur is not None
        bar = self._cur.to_bar(self.symbol, 1)
        self._last_closed_start = bar.start
        self._cur = None
        return bar

    def _volume(self, tick: Tick) -> float:
        if tick.cum_volume is not None:
            day = ist_day(tick.ts)
            prev = self._last_cum
            fresh_baseline = prev is None or day != self._cum_day or tick.cum_volume < prev
            self._last_cum = tick.cum_volume
            self._cum_day = day
            # The first cumulative reading only sets a baseline; attributing the whole day's
            # volume to one bar would fake a giant spike when connecting mid-session.
            return 0.0 if fresh_baseline else tick.cum_volume - prev
        return tick.qty or 0.0

    def _side(self, tick: Tick) -> int:
        side = 0
        bid, ask = tick.bid, tick.ask
        if bid is not None and ask is not None and ask > bid:
            if tick.price >= ask:
                side = 1
            elif tick.price <= bid:
                side = -1
            else:
                mid = (bid + ask) / 2
                side = 1 if tick.price > mid else -1 if tick.price < mid else 0
        if side == 0 and self._last_price is not None:
            if tick.price > self._last_price:
                side = 1
            elif tick.price < self._last_price:
                side = -1
            else:
                side = self._last_side
        self._last_price = tick.price
        if side != 0:
            self._last_side = side
        return side


class Resampler:
    """Aggregates closed 1-minute bars into ``tf``-minute bars anchored to the session open."""

    def __init__(self, symbol: str, tf: int, open_min: int, close_min: int) -> None:
        self.symbol = symbol
        self.tf = tf
        self._open_min = open_min
        self._close_min = close_min
        self._cur: Bar | None = None

    def on_bar(self, bar: Bar) -> list[Bar]:
        if self.tf == 1:
            return [bar]
        start = bucket_start(bar.start, self.tf, self._open_min)
        out: list[Bar] = []
        if self._cur is not None and start != self._cur.start:
            out.append(self._cur)  # gap: the previous bucket never saw its last minute
            self._cur = None
        self._cur = self._merge(self._cur, bar, start)
        if bar.end >= self._bucket_end(self._cur):
            out.append(self._cur)
            self._cur = None
        return out

    def flush(self, now: int, grace: int) -> list[Bar]:
        if self._cur is not None and now >= self._bucket_end(self._cur) + grace:
            bar, self._cur = self._cur, None
            return [bar]
        return []

    def partial(self) -> Bar | None:
        return self._cur

    def _bucket_end(self, bar: Bar) -> int:
        return min(bar.end, session_close_ts(bar.start, self._close_min))

    def _merge(self, cur: Bar | None, bar: Bar, start: int) -> Bar:
        if cur is None:
            return replace(bar, start=start, tf=self.tf)
        return replace(
            cur,
            high=max(cur.high, bar.high),
            low=min(cur.low, bar.low),
            close=bar.close,
            volume=cur.volume + bar.volume,
            buy_volume=cur.buy_volume + bar.buy_volume,
            sell_volume=cur.sell_volume + bar.sell_volume,
            oi=bar.oi if bar.oi is not None else cur.oi,
        )


def combine(partial: Bar | None, forming: Bar | None, tf: int, open_min: int) -> Bar | None:
    """Merge a resampler's partial bar with the forming 1-minute bar for live display."""
    if forming is None:
        return partial
    start = bucket_start(forming.start, tf, open_min)
    if partial is None or partial.start != start:
        return replace(forming, start=start, tf=tf)
    return replace(
        partial,
        high=max(partial.high, forming.high),
        low=min(partial.low, forming.low),
        close=forming.close,
        volume=partial.volume + forming.volume,
        buy_volume=partial.buy_volume + forming.buy_volume,
        sell_volume=partial.sell_volume + forming.sell_volume,
    )


class BarHistory:
    """Bounded bar store addressed by a monotonically increasing bar index."""

    def __init__(self, maxlen: int) -> None:
        self._bars: deque[Bar] = deque(maxlen=maxlen)
        self._count = 0

    def append(self, bar: Bar) -> int:
        self._bars.append(bar)
        self._count += 1
        return self._count - 1

    @property
    def first_index(self) -> int:
        return self._count - len(self._bars)

    @property
    def last_index(self) -> int:
        return self._count - 1

    def __len__(self) -> int:
        return len(self._bars)

    def get(self, idx: int) -> Bar:
        pos = idx - self.first_index
        if pos < 0 or pos >= len(self._bars):
            raise IndexError(f"bar index {idx} outside history")
        return self._bars[pos]

    def slice(self, start: int, end: int) -> list[Bar]:
        """Bars with index in [start, end], clipped to what is retained."""
        lo = max(start, self.first_index) - self.first_index
        hi = min(end, self.last_index) - self.first_index
        if hi < lo:
            return []
        return [self._bars[i] for i in range(lo, hi + 1)]

    def tail(self, n: int) -> list[Bar]:
        return list(self._bars)[-n:] if n > 0 else []
