"""Warm-up data checks that change what the engine sees: price jumps from corporate actions.

A split, bonus or demerger makes yesterday's prices meaningless today: a 1:1 bonus halves the
price overnight, and every zone built before it sits 50% away from the market. Broker minute
history is not adjusted for these. So before the warm-up, each stock's history is cut at its last
overnight jump of ``JUMP`` or more and the cut is reported in health; indices are never cut. A
genuine crash of that size is cut too, which costs only zones far from the price.
"""

from __future__ import annotations

from typing import Any

from .models import Bar
from .sectors import is_index
from .timeutil import ist_day

JUMP = 0.20  # an overnight move this large in an F&O stock is nearly always a corporate action


def trim_jumps(bars: list[Bar]) -> tuple[list[Bar], list[dict[str, Any]]]:
    """Time-sorted bars -> (bars from each stock's last overnight jump on, the jumps found)."""
    last: dict[str, Bar] = {}
    cut: dict[str, dict[str, Any]] = {}
    for bar in bars:
        prev = last.get(bar.symbol)
        last[bar.symbol] = bar
        if prev is None or is_index(bar.symbol) or ist_day(prev.start) == ist_day(bar.start) or prev.close <= 0:
            continue
        move = bar.open / prev.close - 1
        if abs(move) >= JUMP:
            cut[bar.symbol] = {"symbol": bar.symbol, "at": bar.start, "move_pct": round(move * 100, 1),
                               "dropped": 0}
    if not cut:
        return bars, []
    kept: list[Bar] = []
    for bar in bars:
        c = cut.get(bar.symbol)
        if c is not None and bar.start < c["at"]:
            c["dropped"] += 1
            continue
        kept.append(bar)
    return kept, sorted(cut.values(), key=lambda c: c["symbol"])


def jump_text(jump: dict[str, Any]) -> str:
    return (f"{jump['symbol']}: opened {jump['move_pct']:+.1f}% from the previous close (a split, bonus or "
            f"demerger?); its {jump['dropped']} earlier minutes were left out of the warm-up")
