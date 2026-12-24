"""Scanner configuration. Every threshold lives here; none are buried in the detectors."""

from __future__ import annotations

from dataclasses import dataclass, field, fields

NSE_OPEN_MIN = 9 * 60 + 15
NSE_CLOSE_MIN = 15 * 60 + 30
# The pre-open session: orders are taken from 09:00 until 09:07 (the exchange shuts the book at random between 09:07
# and 09:08), the call auction matches them by 09:08, and its price is the day's open. Normal trading starts at 09:15.
PRE_OPEN_MIN = 9 * 60
ORDERS_SHUT_MIN = 9 * 60 + 7
AUCTION_MIN = 9 * 60 + 8


@dataclass(frozen=True, slots=True)
class ScoreWeights:
    """Points each factor can contribute. They are normalised to a 0-100 score."""

    displacement: float = 20
    fvg: float = 15
    volume: float = 15
    delta: float = 10
    sweep: float = 15
    htf: float = 15
    freshness: float = 10

    def total(self) -> float:
        return sum(getattr(self, f.name) for f in fields(self))

    def as_dict(self) -> dict[str, float]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


@dataclass(frozen=True, slots=True)
class ScannerConfig:
    timeframes: tuple[int, ...] = (5, 15)
    session_open_min: int = NSE_OPEN_MIN
    session_close_min: int = NSE_CLOSE_MIN
    opening_range_min: int = 15

    # Market structure
    swing_left: int = 3
    swing_right: int = 2
    atr_period: int = 14
    break_on_close: bool = True

    # Order blocks
    min_displacement_atr: float = 0.8
    ob_lookback: int = 5
    zone_mode: str = "wick"  # "wick": full candle range; "body": proximal edge at the body
    max_zone_atr: float = 3.0
    volume_lookback: int = 20
    zone_max_age_bars: int = 300  # in bars of the zone's own timeframe
    keep_broken_zones: int = 6

    # Liquidity
    eq_tolerance_atr: float = 0.1
    sweep_min_penetration_atr: float = 0.05
    sweep_window: int = 3
    sweep_lookback_bars: int = 3
    max_levels_per_side: int = 12

    # Plumbing
    bar_history: int = 600
    flush_grace_sec: int = 2
    weights: ScoreWeights = field(default_factory=ScoreWeights)

    def __post_init__(self) -> None:
        if not self.timeframes:
            raise ValueError("timeframes must not be empty")
        if any(tf <= 0 for tf in self.timeframes):
            raise ValueError("timeframes must be positive minutes")
        if tuple(sorted(set(self.timeframes))) != self.timeframes:
            raise ValueError("timeframes must be unique and ascending, e.g. (5, 15)")
        if self.swing_left < 1 or self.swing_right < 1:
            raise ValueError("swing_left and swing_right must be >= 1")
        if self.atr_period < 1:
            raise ValueError("atr_period must be >= 1")
        if self.zone_mode not in ("wick", "body"):
            raise ValueError("zone_mode must be 'wick' or 'body'")
        if self.sweep_window < 0:
            raise ValueError("sweep_window must be >= 0")
        if not 0 <= self.session_open_min < self.session_close_min <= 24 * 60:
            raise ValueError("session window is invalid")
        if self.weights.total() <= 0:
            raise ValueError("score weights must sum to a positive number")
