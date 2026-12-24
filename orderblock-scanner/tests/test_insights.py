"""Session stats, setup cards, the market pulse, sectors and the grade calibration."""

import asyncio

import pytest

from obscan import insights as I
from obscan.__main__ import main
from obscan.calibrate import Touch, collect, report
from obscan.config import ScannerConfig
from obscan.controller import Controller
from obscan.engine import Scanner, SymbolEngine
from obscan.feeds.simulator import MARKET_SYMBOLS, SimulatedFeed
from obscan.indices import INDEX_SYMBOLS
from obscan.models import BreakKind, Direction, Tick, Trend, Zone, ZoneState
from obscan.pulse import setup_dict, snapshot
from obscan.runtime import IdleFeed, Runtime
from obscan.sectors import INDEX, OTHER, is_index, sector_of
from obscan.session import SessionStats
from obscan.telegram import format_alert
from tests.helpers import bar, ts

CFG = ScannerConfig()


def zone(direction=Direction.BULL, top=101.0, bottom=100.0, tf=5, touches=0, zid="Z1", score=60):
    return Zone(zid, "TEST", tf, direction, top, bottom, ts(0, 9, 30), ts(0, 9, 35), BreakKind.BOS,
                1.2, 0.3, 1.5, 0.2, False, True, ZoneState.FRESH, touches, score)


def engine_at(price, minute_ts, trend=Trend.UP, vwap_bars=None):
    """A symbol engine with today's session fed and a fixed structure trend."""
    eng = SymbolEngine("TEST", CFG)
    for b in vwap_bars or [bar(ts(0, 9, 15), 100, 101, 99.5, 100.5, 1000)]:
        eng.session.on_bar(b)
    eng.last_price, eng.last_ts = price, minute_ts
    eng.trend = lambda tf: trend
    return eng


# ----- session --------------------------------------------------------------------------------
def test_session_vwap_rollover_and_path():
    s = SessionStats(CFG.session_open_min)
    assert s.on_bar(bar(ts(0, 9, 15), 100, 102, 99, 101, 1000)) is None
    s.on_bar(bar(ts(0, 9, 16), 101, 103, 100, 102, 3000))
    assert s.vwap() == pytest.approx((100.6667 * 1000 + 101.6667 * 3000) / 4000, rel=1e-4)
    assert s.path == [(0, 101), (1, 102)] and s.path_pct()[-1] == (1, 2.0)
    assert s.change_from_open(103) == pytest.approx(3.0)
    forming = bar(ts(0, 9, 17), 102, 104, 102, 104, 1000)
    assert s.vwap(forming) > s.vwap()
    rolled = s.on_bar(bar(ts(1, 9, 15), 110, 111, 109, 110, 0))
    assert (rolled.high, rolled.low, rolled.close) == (103, 99, 102)
    assert s.prev_close == 102 and s.vwap() is None  # volume-less bar (an index)
    tomorrow = bar(ts(2, 9, 15), 120, 121, 119, 120, 10)
    assert s.day_open(tomorrow) == 120 and s.change_from_open(None) is None
    assert s.path_pct(step=5) == [(0, 0.0)]


def test_engine_uses_session_for_prev_close_and_levels():
    eng = SymbolEngine("TEST", CFG)
    for b in [bar(ts(0, 9, 15), 100, 105, 95, 102), bar(ts(1, 9, 15), 103, 104, 101, 103)]:
        eng.on_bar_1m(b)
    assert eng.prev_close == 102 and eng.change_pct() == pytest.approx(103 / 102 * 100 - 100)
    sources = {lv.source for lv in eng.frames[5].liquidity.levels()}
    assert {"PDH", "PDL"} <= sources


def test_engine_takes_the_exchange_previous_close_from_live_ticks():
    # NSE sets the official close after the last trade, so the feed's previous close (what the broker
    # apps show) differs from the previous session's last 1-minute close; live, the day's change uses it.
    eng = SymbolEngine("TEST", CFG)
    for b in [bar(ts(0, 9, 15), 100, 105, 95, 102), bar(ts(1, 9, 15), 103, 104, 101, 103)]:
        eng.on_bar_1m(b)
    assert eng.prev_close == 102  # no tick has carried one: a replay or a backtest
    eng.on_tick(Tick("TEST", ts(1, 9, 16) + 5, 104.0, prev_close=101.5))
    assert eng.prev_close == 101.5 and eng.change_pct() == pytest.approx(104 / 101.5 * 100 - 100)
    eng.on_tick(Tick("TEST", ts(1, 9, 16) + 9, 104.5))  # a tick without the figure keeps the day's figure
    assert eng.prev_close == 101.5
    eng.on_bar_1m(bar(ts(2, 9, 15), 106, 107, 105, 106))  # next day, no tick yet: yesterday's figure is stale
    assert eng.prev_close == 103


# ----- setup pieces ----------------------------------------------------------------------------
def test_bias_entry_stop_and_grade():
    assert I.bias_of({5: Trend.UP, 15: Trend.UP}, 101, 100, 0.5)[:2] == ("bull", 4)
    assert I.bias_of({5: Trend.DOWN, 15: Trend.DOWN}, 99, 100, -0.5)[0] == "bear"
    assert I.bias_of({5: Trend.UP, 15: Trend.DOWN}, 100, None, 0.05)[0] == "neutral"
    bull, bear = zone(), zone(Direction.BEAR, 101, 100)
    assert I.stop_for(bull) == pytest.approx(99.9) and I.stop_for(bear) == pytest.approx(101.1)
    assert I.entry_for(bull, 100.5) == 100.5 and I.entry_for(bull, 102) == 101 and I.entry_for(bear, 98) == 100

    def checks(**ok):
        keys = ("time", "tf_low", "vwap", "room", "fresh")
        return tuple(I.Check(k, ok.get(k, False)) for k in keys)

    assert I.grade_of(checks(time=True, tf_low=True, vwap=True, fresh=True)) == "A"
    assert I.grade_of(checks(time=True, fresh=True)) == "B"
    assert I.grade_of(checks(tf_low=True, room=True, fresh=True)) == "B"
    assert I.grade_of(checks(tf_low=True, fresh=True)) == "C"
    assert I.grade_of(checks(time=True, tf_low=True, vwap=True)) == "C"  # retests stay C
    ev = I.evidence(Direction.BULL, zone(touches=1), 100.5, None, 5, None, ts(0, 13, 5))
    got = {c.key: c.ok for c in ev}
    assert got == {"time": True, "tf_low": True, "vwap": None, "room": None, "fresh": True}
    assert ev[0].label == "13:00-15:30 window"


def test_build_setup_states_and_actions():
    afternoon = ts(0, 13, 30)
    eng = engine_at(100.5, afternoon)
    eng.zones.add(zone())
    eng.frames[5].liquidity.set_reference("PDH", 104.0, ts(0, 9, 15))
    s = I.build_setup(eng)
    assert (s.bias, s.state, s.entry, s.targets[0]) == ("bull", "in_zone", 100.5, 104.0)
    assert s.rr == pytest.approx((104 - 100.5) / (100.5 - 99.9), rel=1e-6)
    assert s.grade == "A" and "In the 5m demand" in s.action and "(CE)" in s.action
    # The plan exits at the fixed 2R every measured number used; the structural level is context only.
    assert s.target == pytest.approx(100.5 + 2 * (100.5 - 99.9))
    assert "target 101.70 (2R, as tested)" in s.action and "next level 104.00" in s.action
    d = setup_dict(s)
    assert d["zone"]["id"] == "Z1" and d["checks"][0]["label"] and d["targets"] == [104.0]
    assert d["target"] == pytest.approx(101.7)

    eng.last_price = 101.2
    assert I.build_setup(eng).state == "approaching"
    eng.last_price = 102.5
    assert "Don't chase" in I.build_setup(eng).action
    eng.zones.add(zone(Direction.BEAR, 103.0, 102.0, zid="Z2"))
    assert I.build_setup(eng).state == "caution"

    lone = engine_at(100.5, afternoon, trend=Trend.DOWN, vwap_bars=[bar(ts(0, 9, 15), 101, 101, 100, 100.6, 1000)])
    assert I.build_setup(lone).state == "no_zone" and "Downtrend" in I.build_setup(lone).action
    flat = engine_at(100.5, afternoon, trend=Trend.NONE, vwap_bars=[bar(ts(0, 9, 15), 100.5, 100.6, 100.4, 100.5, 0)])
    flat.zones.add(zone())
    mixed = I.build_setup(flat)
    assert mixed.state == "mixed" and "inside a 5m demand" in mixed.action
    empty = SymbolEngine("TEST", CFG)
    assert I.build_setup(empty).state == "waiting"


def test_bear_setup_targets_and_no_structural_level():
    eng = engine_at(99.5, ts(0, 10, 0), trend=Trend.DOWN, vwap_bars=[bar(ts(0, 9, 15), 100, 100.2, 99, 100, 500)])
    eng.zones.add(zone(Direction.BEAR, 99.8, 99.2))
    s = I.build_setup(eng)
    assert s.bias == "bear" and s.state == "in_zone" and s.targets == () and s.rr is None
    assert s.target == pytest.approx(s.entry - 2 * (s.stop - s.entry))  # 2R even with no level beyond
    assert "(2R, as tested)" in s.action and "next level" not in s.action and "(PE)" in s.action
    eng.zones.add(zone(Direction.BULL, 97.0, 96.0, zid="D"))
    assert I.build_setup(eng).targets == (97.0,)


# ----- sectors and pulse -----------------------------------------------------------------------
def test_sectors():
    assert sector_of("SBIN") == "PSU BANK" and sector_of("NSE:INFY") == "IT"
    assert sector_of("NSE_INDEX|Nifty 50") == INDEX and is_index("NIFTY") and is_index("NFO:BANKNIFTY26DECFUT")
    assert sector_of("UNKNOWNCO") == OTHER and not is_index("RELIANCE")


def test_snapshot_breadth_ranks_sectors_and_paths():
    symbols = ["RELIANCE", "ONGC", "SBIN", "PNB", "INFY", "TCS"]
    sc = Scanner(symbols, CFG)
    for b in SimulatedFeed(symbols=symbols, seed=5, warmup_days=0).bars(3):
        sc.handle(b)
    setups = {s: I.build_setup(e) for s, e in sc.engines.items()}
    snap = snapshot(sc, setups, with_paths=True)
    b = snap["breadth"]
    assert b["n"] == 6 and b["up"] + b["down"] + b["flat"] == 6
    ranks = sorted(t["rank"] for t in snap["tiles"])
    assert ranks == [1, 2, 3, 4, 5, 6]
    strongest = min(snap["tiles"], key=lambda t: t["rank"])
    assert strongest["chg"] == max(t["chg"] for t in snap["tiles"])
    assert {s["name"] for s in snap["sectors"]} == {"OIL & GAS", "PSU BANK", "IT"}
    assert all(snap["paths"][s] for s in symbols) and len(snap["tiles"][0]["spark"]) <= 32
    assert set(snap["picks"]) <= set(symbols)
    assert "paths" not in snapshot(sc, setups)


def test_market_feed_has_correlated_sectors():
    feed = SimulatedFeed.market(seed=2, warmup_days=0)
    assert feed.symbols == [*INDEX_SYMBOLS, *MARKET_SYMBOLS] and "TATAMOTORS" not in feed.symbols
    with pytest.raises(ValueError):
        SimulatedFeed(profile="nope")


# ----- runtime, controller and Telegram ---------------------------------------------------------
def test_runtime_pulse_and_plan_on_touch_alerts():
    rt = Runtime(IdleFeed(["AAA", "BBB"]), CFG, 0)
    for b in SimulatedFeed(symbols=["AAA", "BBB"], seed=3, warmup_days=0).bars(4):
        rt.process(b)
    msg = rt.pulse_message(with_paths=True)
    assert msg["type"] == "pulse" and len(msg["tiles"]) == 2 and set(msg["paths"]) == {"AAA", "BBB"}
    touches = [a for a in rt.alerts if a["kind"] == "zone_touched"]
    assert touches, "the simulator should produce zone touches in four days"
    planned = [a for a in touches if "plan" in a]
    for a in planned:
        assert a["plan"].startswith(f"Grade {a['grade']} · stop ")
        assert f"{a['plan']}\n{a['why']}" in format_alert(a)  # the plan, then why it got its tier
    other = {"kind": "sweep", "symbol": "AAA"}
    assert rt._with_plan(other) is other
    assert rt._with_plan({"kind": "zone_touched", "symbol": "ZZZ"})["symbol"] == "ZZZ"


def test_pulse_route_and_picks_command():
    from tests.test_telegram import make_bot, make_runtime, message

    async def body():
        controller = Controller(feed_factory=lambda: SimulatedFeed(symbols=["AAA"], seed=3, warmup_days=2,
                                                                   speed=1e9, live_days=1),
                                cfg=CFG, alert_score=50)
        await controller.start()
        deadline = asyncio.get_running_loop().time() + 20
        while controller.runtime.status != "ended" and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.02)
        pulse = await controller.dispatch("GET", "/api/pulse?paths=1")
        await controller.stop()
        return pulse

    pulse = asyncio.run(body())
    assert pulse["tiles"][0]["symbol"] == "AAA" and "AAA" in pulse["paths"]
    bot, _ = make_bot(make_runtime())
    picks = bot.handle_update(message("/picks"))
    assert picks.startswith("Breadth ") and len(picks.splitlines()) >= 2
    idle, _ = make_bot(None)
    assert idle.handle_update(message("/picks")) == "Starting..."


# ----- calibration --------------------------------------------------------------------------------
def test_calibration_collects_touches_and_reports(capsys):
    symbols = ["AAA", "BBB", "CCC"]
    bars = SimulatedFeed(symbols=symbols, seed=4, warmup_days=0).bars(6)
    touches = collect(bars, symbols)
    assert touches and all(t.grade in "ABC" for t in touches)
    assert set(touches[0].checks) == {"time", "tf_low", "vwap", "room", "fresh"}
    text = report(touches)
    assert "By grade (edge over random entries)" in text and "13:00-15:30 window" in text
    assert report([]) == "No zone touches in this data."
    assert "n=1" in report([Touch(1, {"time": True}, "A", 0.5), Touch(2, {"time": False}, "C", -0.5)])
    main(["calibrate", "--symbols", "AAA,BBB", "--days", "3"])
    assert "first touches" in capsys.readouterr().out


def test_live_calibration_scores_only_plan_carrying_touches(capsys):
    symbols = ["AAA", "BBB", "CCC"]
    bars = SimulatedFeed(symbols=symbols, seed=4, warmup_days=0).bars(6)
    study = collect(bars, symbols)
    live = collect(bars, symbols, live=True)
    card = collect(bars, symbols, live=True, target="card")
    # Live mode keeps only touches whose zone the card names, so it can only be a subset,
    # and the card-target run further drops plans that show no target.
    assert 0 < len(live) <= len(study)
    assert len(card) <= len(live)
    assert all(t.grade in "ABC" for t in live)
    with pytest.raises(ValueError):
        collect(bars, symbols, target="nearest")
    assert "trade R itself" in report(live)
    main(["calibrate", "--symbols", "AAA,BBB", "--days", "3", "--live", "--target", "card", "--cost-bps", "2"])
    out = capsys.readouterr().out
    assert "live timing" in out and "costs 2.0 bps" in out


def test_plan_target_matches_the_backtests_fixed_2r():
    from obscan.evaluate import EvalConfig
    from obscan.evidence import PLAN_RR

    assert PLAN_RR == EvalConfig().rr == 2.0


def test_the_pulse_says_why_each_stock_setup_has_its_grade():
    rt = Runtime(IdleFeed(["AAA", "BBB"]), CFG, 0)
    for b in SimulatedFeed(symbols=["AAA", "BBB"], seed=3, warmup_days=0).bars(2):
        rt.process(b)
    setups = [t["setup"] for t in rt.pulse_message()["tiles"] if t["setup"]["checks"]]
    assert setups and all(s["grade_why"].endswith(f"grade {s['grade']}.") for s in setups)
