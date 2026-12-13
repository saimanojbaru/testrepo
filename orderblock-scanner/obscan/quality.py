"""Warm-up data checks: corporate-action cuts, large-gap warnings, and how liquid each stock is.

A split, bonus or demerger makes yesterday's prices meaningless today: a 1:1 bonus halves the
price overnight, and every zone built before it sits 50% away from the market. Broker minute
history is not adjusted for these. So before the warm-up, each stock's history is cut at its last
overnight jump of ``JUMP`` or more, or at a split, bonus or demerger you enter in the calendar
(smaller ones, such as a 1:10 bonus at about -9%, look like an ordinary news gap), and the cut is
reported in health; indices are never cut. A genuine crash of 20% is cut too, which costs only
zones far from the price. Gaps from ``SUSPECT_GAP`` up to ``JUMP`` are reported, not cut: check
them against the exchange's corporate-action list and enter any that was one.

Liquidity is information only (no rule uses it): the average daily traded value over the
warm-up's finished days, and the exchange tick in basis points of the price. The backtest did
not test either, and the app has no stock bid/ask history to rank spreads by.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .costs import tick_size
from .models import Bar
from .sectors import is_index
from .timeutil import ist_day

JUMP = 0.20  # an overnight move this large in an F&O stock is nearly always a corporate action
SUSPECT_GAP = 0.08  # from here up to JUMP: reported, so a smaller bonus or split can be entered by hand
LIQUIDITY_FLOOR_CR = 100.0  # average daily traded value, rupees crore: below it the stock is flagged
COARSE_TICK_BPS = 2.0  # a tick this large a share of the price is flagged (futures pay a tick a fill)
CRORE = 1e7


def _overnight(bars: list[Bar]):
    """(previous bar, first bar of the next day) for each stock's overnight boundary, in time order."""
    last: dict[str, Bar] = {}
    for bar in bars:
        prev = last.get(bar.symbol)
        last[bar.symbol] = bar
        if prev is None or is_index(bar.symbol) or ist_day(prev.start) == ist_day(bar.start) or prev.close <= 0:
            continue
        yield prev, bar


def trim_jumps(bars: list[Bar], forced: dict[str, int] | None = None) -> tuple[list[Bar], list[dict[str, Any]]]:
    """Time-sorted bars -> (bars from each stock's last cut on, the cuts made).

    ``forced``: symbol -> IST day of a split, bonus or demerger entered in the calendar; the history
    is cut there whatever the size of the move."""
    forced = forced or {}
    cut: dict[str, dict[str, Any]] = {}
    for prev, bar in _overnight(bars):
        move = bar.open / prev.close - 1
        ex_day = forced.get(bar.symbol)
        entered = ex_day is not None and ist_day(prev.start) < ex_day <= ist_day(bar.start)
        if entered or abs(move) >= JUMP:
            cut[bar.symbol] = {"symbol": bar.symbol, "at": bar.start, "move_pct": round(move * 100, 1),
                               "dropped": 0, "reason": "calendar" if entered else "jump"}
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


def suspect_gaps(bars: list[Bar]) -> list[dict[str, Any]]:
    """Overnight gaps from ``SUSPECT_GAP`` up to ``JUMP``: possibly a smaller corporate action, not cut."""
    out = []
    for prev, bar in _overnight(bars):
        move = bar.open / prev.close - 1
        if SUSPECT_GAP <= abs(move) < JUMP:
            pct = round(move * 100, 1)
            out.append({"symbol": bar.symbol, "at": bar.start, "move_pct": pct,
                        "text": f"{bar.symbol} opened {pct:+.1f}% from the previous close: if that was a split, "
                                "bonus or demerger, enter it in the calendar (Settings) so the warm-up is cut there"})
    return out


def daily_turnover_cr(bars: list[Bar], today: int | None = None) -> dict[str, float]:
    """Average traded value a day (close x volume summed over the day), rupees crore, per stock,
    over the finished days in ``bars`` (``today`` is still forming and left out)."""
    by_day: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for bar in bars:
        if bar.tf != 1 or is_index(bar.symbol):
            continue
        day = ist_day(bar.start)
        if day != today:
            by_day[bar.symbol][day] += bar.close * bar.volume
    return {sym: round(sum(days.values()) / len(days) / CRORE, 1) for sym, days in by_day.items() if days}


def liquidity(adtv_cr: float | None, price: float | None) -> dict[str, Any]:
    """Turnover and tick for one stock, with plain-language flags (information, not a rule)."""
    tick = tick_size(price) if price else None
    tick_bps = round(tick / price * 1e4, 1) if tick and price else None
    flags = []
    if adtv_cr is not None and adtv_cr < LIQUIDITY_FLOOR_CR:
        flags.append(f"turnover ₹{adtv_cr:,.0f} cr a day, below ₹{LIQUIDITY_FLOOR_CR:,.0f} cr")
    if tick_bps is not None and tick_bps >= COARSE_TICK_BPS:
        flags.append(f"tick ₹{tick:.2f} = {tick_bps:.1f} bps of the price")
    return {"adtv_cr": adtv_cr, "tick": tick, "tick_bps": tick_bps, "flags": flags}


def jump_text(jump: dict[str, Any]) -> str:
    if jump.get("reason") == "calendar":
        return (f"{jump['symbol']}: corporate action entered in the calendar (opened {jump['move_pct']:+.1f}%); "
                f"its {jump['dropped']} earlier minutes were left out of the warm-up")
    return (f"{jump['symbol']}: opened {jump['move_pct']:+.1f}% from the previous close (a split, bonus or "
            f"demerger?); its {jump['dropped']} earlier minutes were left out of the warm-up")
