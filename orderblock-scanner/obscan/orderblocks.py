"""Order-block construction from a confirmed structure break.

For a bullish break of swing high ``p`` at bar ``b``:
  1. the pullback extreme ``m`` is the lowest low between ``p`` and ``b``;
  2. the order block is the last bearish candle at or before ``m`` (searching back
     ``ob_lookback`` bars), else the extreme candle itself;
  3. the impulse leg (bars after the OB up to ``b``) must show displacement: a candle
     body of at least ``min_displacement_atr`` x ATR;
  4. the zone's proximal edge is the OB candle's high (or body top in "body" mode), its
     distal edge is the leg's extreme low, which is where the idea is proven wrong.
Bearish is the mirror image. Only bars up to ``b`` are read: the zone is born at the
close of the breaking bar and never sees the future.
"""

from __future__ import annotations

from collections.abc import Iterable

from .bars import BarHistory
from .config import ScannerConfig
from .models import Bar, Direction, StructureBreak, SweepEvent, Trend, Zone
from .scoring import rescore


def build_order_block(
    brk: StructureBreak,
    history: BarHistory,
    atr: float | None,
    cfg: ScannerConfig,
    recent_sweeps: Iterable[SweepEvent],
    htf_trend: Trend | None,
) -> Zone | None:
    if atr is None or atr <= 0:
        return None
    bull = brk.direction is Direction.BULL
    b = brk.index
    p = max(brk.swing.index, history.first_index)
    leg_extreme = _extreme_index(history, p, b, bull)
    anchor = min(leg_extreme, b - 1)
    if anchor < history.first_index:
        return None
    ob_idx = _find_ob_candle(history, anchor, cfg.ob_lookback, bull)
    ob = history.get(ob_idx)
    impulse = history.slice(ob_idx + 1, b)
    if not impulse:
        return None
    displacement = max(bar.body for bar in impulse) / atr
    if displacement < cfg.min_displacement_atr:
        return None
    top, bottom = _zone_edges(history.slice(ob_idx, anchor), ob, bull, cfg.zone_mode)
    if top <= bottom or (top - bottom) > cfg.max_zone_atr * atr:
        return None
    swept = any(
        s.direction is brk.direction and ob_idx - cfg.sweep_lookback_bars <= s.index <= b
        for s in recent_sweeps
    )
    zone = Zone(
        id=f"{brk.symbol}:{brk.tf}:{brk.direction.value}:{ob.start}",
        symbol=brk.symbol,
        tf=brk.tf,
        direction=brk.direction,
        top=top,
        bottom=bottom,
        ob_time=ob.start,
        created_time=brk.time,
        break_kind=brk.kind,
        displacement_atr=round(displacement, 3),
        fvg_atr=round(_largest_fvg(history.slice(ob_idx, b), bull) / atr, 3),
        rvol=round(_relative_volume(history, ob_idx, impulse, cfg.volume_lookback), 3),
        delta_ratio=round(_delta_ratio(impulse, brk.direction), 3),
        swept_liquidity=swept,
        htf_aligned=_htf_alignment(htf_trend, bull),
        last_change_time=brk.time,
    )
    return rescore(zone, cfg.weights)


def _extreme_index(history: BarHistory, start: int, end: int, bull: bool) -> int:
    best_idx, best_val = start, None
    for offset, bar in enumerate(history.slice(start, end)):
        val = bar.low if bull else bar.high
        better = best_val is None or (val <= best_val if bull else val >= best_val)
        if better:  # ties resolve to the latest bar, closest to the impulse
            best_idx, best_val = max(start, history.first_index) + offset, val
    return best_idx


def _find_ob_candle(history: BarHistory, anchor: int, lookback: int, bull: bool) -> int:
    stop = max(history.first_index, anchor - lookback)
    for idx in range(anchor, stop - 1, -1):
        bar = history.get(idx)
        if (bull and bar.is_bear) or (not bull and bar.is_bull):
            return idx
    return anchor


def _zone_edges(span: list[Bar], ob: Bar, bull: bool, mode: str) -> tuple[float, float]:
    if bull:
        proximal = max(ob.open, ob.close) if mode == "body" else ob.high
        distal = min([ob.low] + [bar.low for bar in span])
        return proximal, distal
    proximal = min(ob.open, ob.close) if mode == "body" else ob.low
    distal = max([ob.high] + [bar.high for bar in span])
    return distal, proximal


def _largest_fvg(bars: list[Bar], bull: bool) -> float:
    gap = 0.0
    for k in range(2, len(bars)):
        first, third = bars[k - 2], bars[k]
        size = third.low - first.high if bull else first.low - third.high
        gap = max(gap, size)
    return gap


def _relative_volume(history: BarHistory, ob_idx: int, impulse: list[Bar], lookback: int) -> float:
    prior = history.slice(ob_idx - lookback, ob_idx - 1)
    base = sum(bar.volume for bar in prior) / len(prior) if prior else 0.0
    if base <= 0:
        return 0.0  # no volume information (e.g. an index): contributes nothing
    return (sum(bar.volume for bar in impulse) / len(impulse)) / base


def _delta_ratio(impulse: list[Bar], direction: Direction) -> float:
    volume = sum(bar.volume for bar in impulse)
    if volume <= 0:
        return 0.0
    return direction.sign * sum(bar.delta for bar in impulse) / volume


def _htf_alignment(htf_trend: Trend | None, bull: bool) -> bool | None:
    if htf_trend is None or htf_trend is Trend.NONE:
        return None
    return htf_trend is (Trend.UP if bull else Trend.DOWN)
