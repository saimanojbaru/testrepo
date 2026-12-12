"""Builders for deterministic test bars."""

from __future__ import annotations

from obscan.models import Bar
from obscan.timeutil import day_start_utc

BASE_DAY = 20454  # 2026-01-01 (IST); a Thursday


def ts(day_offset: int, hh: int, mm: int, ss: int = 0) -> int:
    return day_start_utc(BASE_DAY + day_offset) + hh * 3600 + mm * 60 + ss


def bar(start: int, o: float, h: float, low: float, c: float, v: float = 1000.0,
        tf: int = 1, symbol: str = "TEST", buy: float | None = None) -> Bar:
    buy_v = v / 2 if buy is None else buy
    return Bar(symbol, start, tf, o, h, low, c, v, buy_v, v - buy_v)


def series(ohlc: list[tuple[float, float, float, float]], tf: int = 5, start: int | None = None,
           volumes: list[float] | None = None, symbol: str = "TEST") -> list[Bar]:
    first = ts(0, 9, 15) if start is None else start
    out = []
    for i, (o, h, low, c) in enumerate(ohlc):
        v = volumes[i] if volumes else 1000.0
        buy = v * 0.75 if c > o else v * 0.25 if c < o else v / 2
        out.append(bar(first + i * tf * 60, o, h, low, c, v, tf, symbol, buy))
    return out


# A bearish BOS (bar 7) followed by a bullish CHoCH (bar 12). Hand-checked expectations
# live in test_orderblocks.py.
REVERSAL = [
    (100.0, 101.0, 99.5, 100.5),   # 0
    (100.5, 101.5, 100.0, 101.0),  # 1
    (101.0, 101.2, 98.0, 98.5),    # 2  swing low 98 (confirmed at 4)
    (98.5, 100.5, 98.4, 100.2),    # 3
    (100.2, 102.0, 100.0, 101.8),  # 4
    (101.8, 104.0, 101.5, 103.6),  # 5  swing high 104 (confirmed at 7)
    (103.6, 103.9, 101.0, 101.3),  # 6
    (101.3, 101.5, 97.5, 97.8),    # 7  closes below 98 -> bearish BOS
    (97.8, 98.2, 95.0, 95.5),      # 8
    (95.5, 96.0, 94.0, 94.4),      # 9  swing low 94 (confirmed at 11); last bearish candle
    (94.4, 98.0, 94.2, 97.8),      # 10 impulse
    (97.8, 99.0, 97.5, 98.8),      # 11 FVG: low 97.5 > bar 9 high 96
    (98.8, 104.5, 98.6, 104.3),    # 12 closes above 104 -> bullish CHoCH
]
REVERSAL_VOLUMES = [1000.0] * 10 + [2500.0, 2000.0, 3000.0]
