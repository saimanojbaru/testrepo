"""Immutable domain types shared by the engine, feeds and server.

Every record is a frozen dataclass: state changes produce a new object via
``dataclasses.replace`` so an event handed to the UI can never change underneath it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Direction(str, Enum):
    BULL = "bull"
    BEAR = "bear"

    @property
    def sign(self) -> int:
        return 1 if self is Direction.BULL else -1


class Trend(str, Enum):
    UP = "up"
    DOWN = "down"
    NONE = "none"


class BreakKind(str, Enum):
    BOS = "BOS"
    CHOCH = "CHoCH"


class ZoneState(str, Enum):
    FRESH = "fresh"
    TESTED = "tested"
    PARTIAL = "partial"
    BROKEN = "broken"

    @property
    def rank(self) -> int:
        return _ZONE_STATE_RANK[self]


_ZONE_STATE_RANK = {
    ZoneState.FRESH: 0,
    ZoneState.TESTED: 1,
    ZoneState.PARTIAL: 2,
    ZoneState.BROKEN: 3,
}


class LevelState(str, Enum):
    ACTIVE = "active"
    PIERCED = "pierced"
    SWEPT = "swept"
    BROKEN = "broken"


@dataclass(frozen=True, slots=True)
class Tick:
    symbol: str
    ts: int
    price: float
    cum_volume: float | None = None
    qty: float | None = None
    bid: float | None = None
    ask: float | None = None
    oi: float | None = None
    prev_close: float | None = None  # previous session's close, as the exchange reports it
    atp: float | None = None  # today's average traded price, as the exchange reports it
    open: float | None = None  # the day's open as the feed states it (Kite); see ``drivers.PriceBook.opening``
    iep: float | None = None  # the auction's indicative equilibrium price while an auction runs (Upstox)


@dataclass(frozen=True, slots=True)
class Bar:
    """Left-labelled OHLCV bar; ``start`` is UTC epoch seconds, ``tf`` is minutes."""

    symbol: str
    start: int
    tf: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    buy_volume: float = 0.0
    sell_volume: float = 0.0
    oi: float | None = None

    @property
    def end(self) -> int:
        return self.start + self.tf * 60

    @property
    def delta(self) -> float:
        return self.buy_volume - self.sell_volume

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def is_bull(self) -> bool:
        return self.close > self.open

    @property
    def is_bear(self) -> bool:
        return self.close < self.open


@dataclass(frozen=True, slots=True)
class Heartbeat:
    """Clock signal so bars close on time even when a symbol stops trading."""

    ts: int


@dataclass(frozen=True, slots=True)
class Swing:
    kind: str  # "high" | "low"
    price: float
    index: int
    time: int
    confirmed_index: int
    confirmed_time: int


@dataclass(frozen=True, slots=True)
class StructureBreak:
    symbol: str
    tf: int
    direction: Direction
    kind: BreakKind
    level: float
    swing: Swing
    index: int
    time: int  # close of the breaking bar: the moment the break became known


@dataclass(frozen=True, slots=True)
class Zone:
    id: str
    symbol: str
    tf: int
    direction: Direction
    top: float
    bottom: float
    ob_time: int
    created_time: int
    break_kind: BreakKind
    displacement_atr: float
    fvg_atr: float
    rvol: float
    delta_ratio: float
    swept_liquidity: bool
    htf_aligned: bool | None
    state: ZoneState = ZoneState.FRESH
    touches: int = 0
    score: int = 0
    factors: tuple[tuple[str, float], ...] = ()
    last_change_time: int = 0
    broken_time: int | None = None

    @property
    def mid(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def is_active(self) -> bool:
        return self.state is not ZoneState.BROKEN

    def distance_pct(self, price: float) -> float:
        """Signed % distance from price to the zone: 0 inside, positive when price is on
        the zone's 'correct' side (above demand, below supply), negative when beyond it."""
        if self.bottom <= price <= self.top:
            return 0.0
        if self.direction is Direction.BULL:
            edge = self.top if price > self.top else self.bottom
            return (price - edge) / price * 100
        edge = self.bottom if price < self.bottom else self.top
        return (edge - price) / price * 100


@dataclass(frozen=True, slots=True)
class LiquidityLevel:
    id: str
    symbol: str
    tf: int
    side: str  # "BSL": buy stops resting above highs; "SSL": sell stops below lows
    source: str  # swing | EQH | EQL | PDH | PDL | ORH | ORL
    price: float
    created_time: int
    count: int = 1
    state: LevelState = LevelState.ACTIVE
    pierce_index: int | None = None
    extreme: float | None = None
    resolved_time: int | None = None


@dataclass(frozen=True, slots=True)
class BarClosed:
    bar: Bar


@dataclass(frozen=True, slots=True)
class ZoneEvent:
    kind: str  # created | touched | partial | broken | expired
    zone: Zone
    time: int


@dataclass(frozen=True, slots=True)
class LevelEvent:
    kind: str  # created | updated | broken | removed
    level: LiquidityLevel
    time: int


@dataclass(frozen=True, slots=True)
class SweepEvent:
    level: LiquidityLevel
    direction: Direction  # BULL = sell-side swept (stop hunt below lows), BEAR = buy-side
    index: int
    time: int
    extreme: float
