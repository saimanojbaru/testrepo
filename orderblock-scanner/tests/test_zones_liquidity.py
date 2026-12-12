from obscan.config import ScannerConfig
from obscan.liquidity import LiquidityTracker
from obscan.models import (
    BreakKind,
    Direction,
    LevelEvent,
    LevelState,
    SweepEvent,
    Swing,
    Zone,
    ZoneState,
)
from obscan.scoring import rescore
from obscan.zones import ZoneBook
from tests.helpers import bar, ts

CFG = ScannerConfig()


def demand(top=101.0, bottom=99.0, created=None, tf=5, zid="d1") -> Zone:
    z = Zone(id=zid, symbol="TEST", tf=tf, direction=Direction.BULL, top=top, bottom=bottom,
             ob_time=ts(0, 9, 15), created_time=created or ts(0, 9, 30), break_kind=BreakKind.BOS,
             displacement_atr=1.5, fvg_atr=0.2, rvol=1.5, delta_ratio=0.2, swept_liquidity=False,
             htf_aligned=True)
    return rescore(z, CFG.weights)


def supply(top=101.0, bottom=99.0) -> Zone:
    from dataclasses import replace
    return rescore(replace(demand(top, bottom), id="s1", direction=Direction.BEAR), CFG.weights)


def m(minute: int, o, h, low, c):
    return bar(ts(0, 9, 30 + minute), o, h, low, c)


def test_zone_lifecycle_fresh_tested_partial_broken():
    book = ZoneBook(CFG)
    z = demand()
    assert [e.kind for e in book.add(z)] == ["created"]
    assert book.add(z) == []  # duplicate ignored
    assert book.on_bar(m(0, 103, 104, 102, 103)) == []
    ev = book.on_bar(m(1, 103, 103, 100.5, 102))  # wick into the upper half
    assert [e.kind for e in ev] == ["touched"]
    tested = book.active()[0]
    assert tested.state is ZoneState.TESTED and tested.touches == 1 and tested.score < z.score
    assert book.on_bar(m(2, 102, 102.5, 100.8, 101.5)) == []  # still inside: same touch
    ev = book.on_bar(m(3, 101.5, 101.6, 99.5, 100.2))  # through the midpoint
    assert [e.kind for e in ev] == ["partial"]
    book.on_bar(m(4, 100.2, 103, 100.1, 102.8))
    book.on_bar(m(5, 102.8, 104, 102.5, 103.5))  # leaves the zone
    ev = book.on_bar(m(6, 103.5, 103.5, 100.9, 101.2))  # second touch
    assert [e.kind for e in ev] == ["touched"] and ev[0].zone.touches == 2
    ev = book.on_bar(m(7, 101.2, 101.3, 98.0, 98.5))  # closes below the distal edge
    assert [e.kind for e in ev] == ["broken"]
    assert book.active() == [] and book.broken[0].state is ZoneState.BROKEN
    assert book.broken[0].broken_time == m(7, 0, 0, 0, 0).end
    assert book.for_display() == [book.broken[0]]


def test_wick_below_without_close_does_not_break():
    book = ZoneBook(CFG)
    book.add(demand())
    ev = book.on_bar(m(0, 101, 101.5, 97.0, 100.0))
    assert [e.kind for e in ev] == ["touched", "partial"]
    assert book.active()[0].state is ZoneState.PARTIAL


def test_supply_zone_mirror():
    book = ZoneBook(CFG)
    book.add(supply())
    assert [e.kind for e in book.on_bar(m(0, 98, 99.5, 97.5, 98))] == ["touched"]
    assert [e.kind for e in book.on_bar(m(1, 98, 101.5, 98, 101.2))] == ["broken"]


def test_zone_ignores_bars_before_its_creation_and_expires():
    cfg = ScannerConfig(zone_max_age_bars=2)
    book = ZoneBook(cfg)
    book.add(demand(created=ts(0, 9, 40), tf=1))
    assert book.on_bar(m(5, 100, 100, 99.5, 100)) == []  # 9:35 bar predates the zone
    assert book.on_bar(m(10, 103, 103, 102, 102)) == []
    ev = book.on_bar(m(11, 103, 103, 102, 102))
    assert [e.kind for e in ev] == ["expired"] and book.active() == []


def swing(kind, price, idx=0, confirmed=None):
    t = confirmed or ts(0, 9, 30)
    return Swing(kind, price, idx, t - 900, idx + 2, t)


def test_equal_highs_merge_into_one_level():
    lt = LiquidityTracker("TEST", 5, CFG)
    lt.on_swing(swing("high", 100.0), atr=1.0)
    ev = lt.on_swing(swing("high", 100.05), atr=1.0)
    assert ev[0].kind == "updated"
    (lvl,) = lt.levels()
    assert (lvl.source, lvl.count, lvl.price, lvl.side) == ("EQH", 2, 100.05, "BSL")
    lt.on_swing(swing("high", 101.0), atr=1.0)
    assert len(lt.levels()) == 2


def test_immediate_sweep_closes_back_same_bar():
    lt = LiquidityTracker("TEST", 5, CFG)
    lt.on_swing(swing("high", 100.0), atr=1.0)
    ev = lt.on_bar(bar(ts(0, 9, 30), 99.5, 100.6, 99.4, 99.8, tf=5), idx=10, atr=1.0)
    (sweep,) = ev
    assert isinstance(sweep, SweepEvent)
    assert sweep.direction is Direction.BEAR and sweep.extreme == 100.6
    assert sweep.level.state is LevelState.SWEPT
    assert lt.levels() == [] and lt.recent_sweeps[-1] is sweep


def test_sweep_confirmed_within_window_and_breakout_after_it():
    lt = LiquidityTracker("TEST", 5, CFG)
    lt.on_swing(swing("low", 100.0), atr=1.0)
    assert lt.on_bar(bar(ts(0, 9, 30), 100.5, 100.6, 99.5, 99.7, tf=5), 10, 1.0) == []
    assert lt.levels()[0].state is LevelState.PIERCED
    (ev,) = lt.on_bar(bar(ts(0, 9, 35), 99.7, 100.4, 99.2, 100.3, tf=5), 11, 1.0)
    assert isinstance(ev, SweepEvent) and ev.direction is Direction.BULL and ev.extreme == 99.2

    lt2 = LiquidityTracker("TEST", 5, CFG)
    lt2.on_swing(swing("low", 100.0), atr=1.0)
    events = []
    for i in range(4):
        events += lt2.on_bar(bar(ts(0, 9, 30 + 5 * i), 99.5, 99.8, 99.0, 99.4, tf=5), 10 + i, 1.0)
    assert len(events) == 1 and isinstance(events[0], LevelEvent) and events[0].kind == "broken"


def test_penetration_threshold_and_level_known_before_bar():
    lt = LiquidityTracker("TEST", 5, CFG)  # 0.05 ATR minimum penetration
    lt.on_swing(swing("high", 100.0, confirmed=ts(0, 9, 30)), atr=1.0)
    assert lt.on_bar(bar(ts(0, 9, 30), 99.5, 100.03, 99.4, 99.8, tf=5), 10, 1.0) == []
    early = LiquidityTracker("TEST", 5, CFG)
    early.on_swing(swing("high", 100.0, confirmed=ts(0, 9, 40)), atr=1.0)
    assert early.on_bar(bar(ts(0, 9, 30), 99.5, 101, 99.4, 99.8, tf=5), 10, 1.0) == []


def test_zero_sweep_window_breaks_immediately():
    lt = LiquidityTracker("TEST", 5, ScannerConfig(sweep_window=0))
    lt.on_swing(swing("high", 100.0), atr=1.0)
    (ev,) = lt.on_bar(bar(ts(0, 9, 30), 99.5, 101, 99.4, 100.8, tf=5), 10, 1.0)
    assert ev.kind == "broken"


def test_reference_levels_replace_previous_and_prune_old_swings():
    lt = LiquidityTracker("TEST", 5, ScannerConfig(max_levels_per_side=2))
    lt.set_reference("PDH", 110.0, ts(0, 9, 15))
    ev = lt.set_reference("PDH", 112.0, ts(1, 9, 15))
    assert [e.kind for e in ev] == ["removed", "created"]
    assert [lv.price for lv in lt.levels() if lv.source == "PDH"] == [112.0]
    for i, price in enumerate((90.0, 95.0, 97.0)):
        lt.on_swing(swing("low", price, confirmed=ts(0, 10, i)), atr=1.0)
    lows = sorted(lv.price for lv in lt.levels() if lv.side == "SSL")
    assert lows == [95.0, 97.0]
