import pytest

from obscan.config import ScannerConfig
from obscan.indicators import Atr
from obscan.models import BreakKind, Direction, Trend
from obscan.structure import StructureTracker, SwingDetector
from tests.helpers import REVERSAL, bar, series, ts


def test_atr_matches_wilder_by_hand():
    bars = series([(10, 12, 9, 11), (11, 13, 10, 12), (12, 12.5, 8, 9), (9, 10, 8.5, 9.5)], tf=1)
    atr = Atr(3)
    values = [atr.update(b) for b in bars]
    # TRs: 3, 3 (13-10), 4.5 (12.5-8), 1.5 (10-8.5)
    assert values[0] == 3
    assert values[2] == pytest.approx((3 + 3 + 4.5) / 3)
    assert values[3] == pytest.approx((values[2] * 2 + 1.5) / 3)
    assert atr.ready


def test_swing_is_confirmed_only_after_right_bars_close():
    det = SwingDetector(left=2, right=2)
    bars = series(REVERSAL)
    found = {i: det.on_bar(b, i) for i, b in enumerate(bars)}
    assert found[2] == [] and found[3] == []
    (low,) = found[4]
    assert (low.kind, low.price, low.index, low.confirmed_index) == ("low", 98.0, 2, 4)
    assert low.time == bars[2].start and low.confirmed_time == bars[4].end
    highs = [s for s in found[7] if s.kind == "high"]
    assert highs and highs[0].price == 104.0 and highs[0].index == 5


def test_equal_highs_pivot_only_once():
    det = SwingDetector(left=1, right=1)
    bars = series([(1, 2, 0.5, 1), (1, 5, 0.9, 1), (1, 5, 0.9, 1), (1, 2, 0.9, 1)])
    swings = [s for i, b in enumerate(bars) for s in det.on_bar(b, i) if s.kind == "high"]
    assert len(swings) == 1 and swings[0].index == 1


def test_bos_then_choch_sequence():
    det = SwingDetector(2, 2)
    st = StructureTracker("TEST", 5)
    breaks = []
    for i, b in enumerate(series(REVERSAL)):
        breaks += st.on_bar(b, i)
        for s in det.on_bar(b, i):
            st.on_swing(s)
    assert [(x.index, x.direction, x.kind) for x in breaks] == [
        (7, Direction.BEAR, BreakKind.BOS),
        (12, Direction.BULL, BreakKind.CHOCH),
    ]
    assert st.trend is Trend.UP
    assert st.reference_high is None  # consumed by the break


def test_wick_mode_breaks_on_high_close_mode_does_not():
    swing_bars = series([(10, 11, 9, 10), (10, 12, 9.5, 11), (11, 11.5, 10, 10.5), (10.5, 11, 9.8, 10)])
    probe = bar(ts(0, 9, 35), 10, 12.5, 9.9, 11.8, tf=5)
    for on_close, expected in ((True, 0), (False, 1)):
        det, st = SwingDetector(1, 1), StructureTracker("TEST", 5, break_on_close=on_close)
        for i, b in enumerate(swing_bars):
            st.on_bar(b, i)
            for s in det.on_bar(b, i):
                st.on_swing(s)
        assert st.reference_high is not None and st.reference_high.price == 12
        assert len(st.on_bar(probe, 4)) == expected


def test_config_validation():
    with pytest.raises(ValueError):
        ScannerConfig(timeframes=(15, 5))
    with pytest.raises(ValueError):
        ScannerConfig(timeframes=())
    with pytest.raises(ValueError):
        ScannerConfig(timeframes=(0, 5))
    with pytest.raises(ValueError):
        ScannerConfig(swing_left=0)
    with pytest.raises(ValueError):
        ScannerConfig(atr_period=0)
    with pytest.raises(ValueError):
        ScannerConfig(zone_mode="mean")
    with pytest.raises(ValueError):
        ScannerConfig(sweep_window=-1)
    with pytest.raises(ValueError):
        ScannerConfig(session_open_min=600, session_close_min=500)
