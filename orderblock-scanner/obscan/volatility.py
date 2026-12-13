"""India VIX against its past year, and NIFTY's range so far: the Flow tab's volatility line.

Description only: nothing gates on it. India VIX is NIFTY's 30-day implied volatility. India has
no 3-month counterpart (the US VIX3M), so there is no term structure to read, and a VIX level says
how much options cost, not whether the market is "risk-on". The state is where today's VIX sits
among the past year's closes (``obscan.vix_history``):

    calm below the 25th percentile, normal to the 75th, elevated to the 90th, stressed above.

Quartiles and the top decile: a convention, not a tested threshold. For scale, the option replay
lost more at 30% implied volatility than at 20% (README, "Options"), and no option plan is critical
at an option IV of 25% or more.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from statistics import median
from typing import Any

from .drivers import PriceBook
from .indices import VIX
from .vix_history import FIRST, LAST, NIFTY_RANGES, VIX_CLOSES

STATES = ((25.0, "calm"), (75.0, "normal"), (90.0, "elevated"))
TOP_STATE = "stressed"
_ORDERED = tuple(sorted(VIX_CLOSES))
NIFTY_MEDIAN_RANGE = median(NIFTY_RANGES)


def percentile(value: float, ordered: tuple[float, ...] = _ORDERED) -> float:
    """Share of the closes below ``value`` (ties count half), 0-100."""
    below = bisect_left(ordered, value)
    ties = bisect_right(ordered, value) - below
    return (below + ties / 2) / len(ordered) * 100


def state_of(pct: float) -> str:
    for cut, name in STATES:
        if pct < cut:
            return name
    return TOP_STATE


def volatility(prices: PriceBook, nifty: tuple[float, float, float] | None = None) -> dict[str, Any]:
    """``nifty``: today's (high, low, previous close) when NIFTY is watched."""
    live = prices.last.get(VIX.symbol)
    prev = prices.prev.get(VIX.symbol)
    value = live if live else VIX_CLOSES[-1]
    pct = percentile(value)
    out: dict[str, Any] = {
        "vix": round(value, 2), "live": bool(live), "as_of": None if live else LAST,
        "chg_pct": round((live - prev) / prev * 100, 2) if live and prev else None,
        "pct": round(pct), "state": state_of(pct), "first": FIRST, "last": LAST, "sessions": len(VIX_CLOSES),
        "nifty_range": None, "nifty_median_range": round(NIFTY_MEDIAN_RANGE, 2),
    }
    if nifty is not None:
        high, low, prev_close = nifty
        if prev_close and high >= low:
            out["nifty_range"] = round((high - low) / prev_close * 100, 2)
    return out
