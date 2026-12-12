import pytest

from obscan.config import ScannerConfig, ScoreWeights
from obscan.engine import TimeframeEngine
from obscan.models import (
    BreakKind,
    Direction,
    StructureBreak,
    SweepEvent,
    Trend,
    Zone,
    ZoneState,
)
from obscan.scoring import factor_values, rescore
from tests.helpers import REVERSAL, REVERSAL_VOLUMES, series

CFG = ScannerConfig(timeframes=(5,), swing_left=2, swing_right=2, atr_period=3)


def run(cfg: ScannerConfig = CFG, htf: Trend | None = Trend.UP, ohlc=REVERSAL, volumes=REVERSAL_VOLUMES):
    frame = TimeframeEngine("TEST", 5, cfg)
    events, zones = [], []
    for b in series(ohlc, volumes=volumes):
        ev, zs = frame.on_bar(b, htf)
        events += ev
        zones += zs
    return frame, events, zones


def test_bearish_bos_builds_supply_zone_at_last_up_candle():
    _, _, zones = run()
    bear = next(z for z in zones if z.direction is Direction.BEAR)
    assert bear.break_kind is BreakKind.BOS
    assert (bear.top, bear.bottom) == (104.0, 101.5)  # bar 5's range
    assert bear.displacement_atr == pytest.approx(3.5 / 2.434, abs=0.01)


def test_bullish_choch_builds_demand_zone_with_fvg_and_volume():
    _, _, zones = run()
    bull = next(z for z in zones if z.direction is Direction.BULL)
    bars = series(REVERSAL)
    assert bull.break_kind is BreakKind.CHOCH
    assert (bull.top, bull.bottom) == (96.0, 94.0)  # bar 9: last down candle before the impulse
    assert bull.ob_time == bars[9].start
    assert bull.created_time == bars[12].end  # born at the close of the breaking bar
    assert bull.displacement_atr == pytest.approx(5.5 / 2.541, abs=0.01)
    assert bull.fvg_atr == pytest.approx(1.5 / 2.541, abs=0.01)
    assert bull.rvol == pytest.approx(2500 / 1000, abs=0.01)
    assert bull.delta_ratio == pytest.approx(0.5)  # each impulse bar is 75% buy
    assert bull.htf_aligned is True
    assert bull.state is ZoneState.FRESH and 0 < bull.score <= 100
    assert dict(bull.factors)["fvg"] > 0


def test_body_mode_uses_body_for_proximal_edge():
    cfg = ScannerConfig(timeframes=(5,), swing_left=2, swing_right=2, atr_period=3, zone_mode="body")
    _, _, zones = run(cfg)
    bull = next(z for z in zones if z.direction is Direction.BULL)
    bear = next(z for z in zones if z.direction is Direction.BEAR)
    assert (bull.top, bull.bottom) == (95.5, 94.0)
    assert (bear.top, bear.bottom) == (104.0, 101.8)


def test_weak_displacement_produces_no_zone():
    cfg = ScannerConfig(timeframes=(5,), swing_left=2, swing_right=2, atr_period=3, min_displacement_atr=5.0)
    _, events, zones = run(cfg)
    assert zones == []
    assert any(isinstance(e, StructureBreak) for e in events)  # structure still reported


def test_oversized_zone_is_rejected():
    cfg = ScannerConfig(timeframes=(5,), swing_left=2, swing_right=2, atr_period=3, max_zone_atr=0.5)
    assert run(cfg)[2] == []


def test_no_zone_before_atr_is_ready():
    cfg = ScannerConfig(timeframes=(5,), swing_left=2, swing_right=2, atr_period=50)
    assert run(cfg)[2] == []


def test_htf_alignment_and_unknown_trend():
    _, _, zones = run(htf=Trend.DOWN)
    assert next(z for z in zones if z.direction is Direction.BULL).htf_aligned is False
    _, _, zones = run(htf=None)
    assert all(z.htf_aligned is None for z in zones)
    _, _, zones = run(htf=Trend.NONE)
    assert all(z.htf_aligned is None for z in zones)


def test_zero_volume_instrument_scores_no_volume_or_delta():
    _, _, zones = run(volumes=[0.0] * len(REVERSAL))
    bull = next(z for z in zones if z.direction is Direction.BULL)
    assert bull.rvol == 0 and bull.delta_ratio == 0
    factors = dict(bull.factors)
    assert factors["volume"] == 0 and factors["delta"] == 0


def test_preceding_sweep_is_credited():
    frame = TimeframeEngine("TEST", 5, CFG)
    bars = series(REVERSAL, volumes=REVERSAL_VOLUMES)
    zones = []
    for i, b in enumerate(bars):
        if i == 10:  # pretend a sell-side sweep printed at the low (bar 9)
            frame.liquidity.recent_sweeps.append(
                SweepEvent(level=None, direction=Direction.BULL, index=9, time=b.start, extreme=94.0))
        zones += frame.on_bar(b, Trend.UP)[1]
    bull = next(z for z in zones if z.direction is Direction.BULL)
    assert bull.swept_liquidity is True
    assert dict(bull.factors)["sweep"] > 0


def _zone(**kw) -> Zone:
    base = dict(id="z", symbol="T", tf=5, direction=Direction.BULL, top=101.0, bottom=100.0, ob_time=0,
                created_time=0, break_kind=BreakKind.BOS, displacement_atr=2.0, fvg_atr=0.5, rvol=2.0,
                delta_ratio=0.3, swept_liquidity=True, htf_aligned=True)
    base.update(kw)
    return Zone(**base)


def test_perfect_zone_scores_100_and_weights_normalise():
    assert rescore(_zone(), ScoreWeights()).score == 100
    doubled = ScoreWeights(**{k: v * 2 for k, v in ScoreWeights().as_dict().items()})
    assert rescore(_zone(), doubled).score == 100


def test_score_factors_are_bounded_and_monotonic():
    weak = rescore(_zone(displacement_atr=0.8, fvg_atr=0, rvol=0.5, delta_ratio=-0.2,
                         swept_liquidity=False, htf_aligned=False), ScoreWeights())
    assert all(0 <= v <= 1 for v in factor_values(weak).values())
    assert weak.score == round(20 * 0.4 + 10)  # displacement 0.4 of 20 + freshness 10
    unknown_htf = rescore(_zone(htf_aligned=None), ScoreWeights())
    assert dict(unknown_htf.factors)["htf"] == 7.5
    stale = rescore(_zone(state=ZoneState.PARTIAL), ScoreWeights())
    assert stale.score < 100
