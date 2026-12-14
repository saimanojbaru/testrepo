from dataclasses import replace

from obscan.config import ScannerConfig
from obscan.engine import SymbolEngine
from obscan.models import (
    BreakKind,
    Direction,
    LevelEvent,
    LiquidityLevel,
    StructureBreak,
    SweepEvent,
    Swing,
    Zone,
    ZoneEvent,
    ZoneState,
)
from obscan.serialize import alert_for, overview_row
from tests.helpers import bar, ts


def zone(direction=Direction.BULL, top=101.0, bottom=100.0, score=70, touches=0, state=ZoneState.FRESH, zid="z"):
    return Zone(id=zid, symbol="AAA", tf=5, direction=direction, top=top, bottom=bottom, ob_time=ts(0, 9, 15),
                created_time=ts(0, 9, 30), break_kind=BreakKind.CHOCH, displacement_atr=1, fvg_atr=0, rvol=1,
                delta_ratio=0, swept_liquidity=False, htf_aligned=None, state=state, touches=touches, score=score)


def level(source="PDL", side="SSL"):
    return LiquidityLevel("l1", "AAA", 5, side, source, 99.0, ts(0, 9, 15))


def test_distance_pct_signs():
    d = zone()
    assert d.distance_pct(100.5) == 0
    assert d.distance_pct(102.02) > 0 and d.distance_pct(99.0) < 0
    s = zone(Direction.BEAR)
    assert s.distance_pct(99.0) > 0 and s.distance_pct(102.0) < 0


def test_zone_alerts():
    created = alert_for(ZoneEvent("created", zone(), ts(0, 9, 30)), 60)
    assert created["severity"] == "medium" and "New 5m demand" in created["text"]
    fresh = alert_for(ZoneEvent("touched", zone(touches=1), ts(0, 9, 40)), 60)
    assert fresh["severity"] == "high" and "fresh" in fresh["text"] and fresh["score"] == 70
    retest = alert_for(ZoneEvent("touched", zone(touches=2), ts(0, 9, 50)), 60)
    assert retest["severity"] == "medium" and "retest #2" in retest["text"]
    broken = alert_for(ZoneEvent("broken", zone(Direction.BEAR, touches=1), ts(0, 10, 0)), 60)
    assert broken["severity"] == "high" and "above" in broken["text"]
    assert alert_for(ZoneEvent("partial", zone(), ts(0, 10, 0)), 60) is None
    assert alert_for(ZoneEvent("created", zone(score=10), ts(0, 9, 30)), 60)["severity"] == "info"


def test_liquidity_and_structure_alerts():
    sweep = alert_for(SweepEvent(level(), Direction.BULL, 3, ts(0, 9, 45), 98.5), 60)
    assert sweep["severity"] == "high" and sweep["extreme"] == 98.5 and sweep["level"] == 99.0
    # What happened, not a call: tested, sweeps did not reverse more often than they kept going.
    assert sweep["text"] == "5m PDL 99.00 swept to 98.50, closed back above it"
    assert "reversal" not in sweep["text"] and "bullish" not in sweep["text"]
    minor = alert_for(SweepEvent(level("swing", "BSL"), Direction.BEAR, 3, ts(0, 9, 45), 99.5), 60)
    assert minor["severity"] == "info" and minor["text"].endswith("closed back below it")
    swing = Swing("high", 101, 1, ts(0, 9, 15), 3, ts(0, 9, 30))
    choch = alert_for(StructureBreak("AAA", 5, Direction.BULL, BreakKind.CHOCH, 101, swing, 5, ts(0, 9, 45)), 60)
    assert choch["severity"] == "medium" and choch["kind"] == "CHoCH"
    bos = alert_for(StructureBreak("AAA", 5, Direction.BEAR, BreakKind.BOS, 101, swing, 5, ts(0, 9, 45)), 60)
    assert bos["severity"] == "info"
    breakout = alert_for(LevelEvent("broken", level("PDH", "BSL"), ts(0, 10, 0)), 60)
    assert breakout["kind"] == "breakout" and breakout["direction"] == "bull"
    assert alert_for(LevelEvent("created", level(), ts(0, 10, 0)), 60) is None
    assert alert_for(object(), 60) is None


def test_overview_row_status_and_filters():
    engine = SymbolEngine("AAA", ScannerConfig())
    assert overview_row(engine, 0)["price"] is None
    engine.on_bar_1m(bar(ts(0, 9, 15), 100.6, 100.8, 100.4, 100.5, symbol="AAA"))
    engine.zones.add(zone(top=100.8, bottom=100.0, score=40, zid="d"))
    engine.zones.add(zone(Direction.BEAR, top=105.0, bottom=104.0, score=80, zid="s"))
    row = overview_row(engine, 0)
    assert row["status"] == "in_demand" and row["demand"]["dist"] == 0
    assert row["supply"]["score"] == 80 and row["best_score"] == 80
    assert [z["id"] for z in row["zones"]] == ["d", "s"]
    filtered = overview_row(engine, 50)
    assert filtered["demand"] is None and filtered["status"] == ""
    engine.zones._active["d"] = replace(engine.zones._active["d"], top=100.2, bottom=99.0)
    assert overview_row(engine, 0)["status"] == "near_demand"
