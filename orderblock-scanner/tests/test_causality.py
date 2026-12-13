"""No look-ahead: what the engine says at time t must not depend on data after t.

Run the scanner over a full history and over every prefix cut; every event emitted up to
the cut must be identical in both runs. A detector that peeks at future bars (centred
pivots, forming higher-timeframe candles, backdated zones) fails this test.
"""

import asyncio

import pytest

from obscan.config import ScannerConfig
from obscan.engine import Scanner
from obscan.feeds.simulator import SimulatedFeed
from obscan.models import BarClosed, Heartbeat, SweepEvent, ZoneEvent


@pytest.fixture(scope="module")
def sim_bars():
    return SimulatedFeed(symbols=["AAA", "BBB"], seed=11, warmup_days=0).bars(4)


def fingerprint(event):
    if isinstance(event, BarClosed):
        return None
    if isinstance(event, ZoneEvent):
        z = event.zone
        return ("zone", event.kind, z.id, z.top, z.bottom, z.score, z.state, z.touches, event.time)
    if isinstance(event, SweepEvent):
        return ("sweep", event.level.id, event.direction, event.time)
    return (type(event).__name__, repr(event))


def run(bars):
    scanner = Scanner(["AAA", "BBB"], ScannerConfig())
    out = []
    for b in bars:
        out += [(b.start, f) for f in map(fingerprint, scanner.handle(b)) if f]
    return scanner, out


def test_prefix_runs_match_full_run(sim_bars):
    _, full = run(sim_bars)
    assert any(f[1][0] == "zone" for f in full), "fixture should produce zones"
    for frac in (0.3, 0.55, 0.8):
        cut = sim_bars[int(len(sim_bars) * frac)].start
        prefix_bars = [b for b in sim_bars if b.start < cut]
        _, prefix = run(prefix_bars)
        assert prefix == [f for f in full if f[0] < cut]


def test_zones_are_never_created_before_their_inputs_close(sim_bars):
    scanner, full = run(sim_bars)
    for engine in scanner.engines.values():
        for zone in engine.zones.for_display():
            assert zone.created_time >= zone.ob_time + zone.tf * 60


def test_tick_and_bar_paths_agree():
    """Feeding raw ticks or pre-built bars must give the same zones."""
    feed = SimulatedFeed(symbols=["AAA"], seed=5, warmup_days=0, speed=1e9, live_days=2)

    async def collect():
        return [e async for e in feed.stream()]

    events = asyncio.run(collect())
    tick_scanner = Scanner(["AAA"])
    for e in events:
        tick_scanner.handle(e)
    tick_scanner.handle(Heartbeat(events[-1].ts + 120))

    bar_scanner = Scanner(["AAA"])
    from obscan.bars import TickAggregator
    agg = TickAggregator("AAA", 555, 930)
    bars = []
    for e in events:
        if not isinstance(e, Heartbeat):
            bars += agg.on_tick(e)
    bars += agg.flush(events[-1].ts + 120, 0)
    for b in bars:
        bar_scanner.handle(b)

    def zones(s):
        return sorted((z.id, z.top, z.bottom) for z in s.engines["AAA"].zones.for_display())

    assert zones(tick_scanner) == zones(bar_scanner)
    assert zones(tick_scanner), "fixture should produce zones"


# ----- the trade plan, not just the events ------------------------------------------------------
def plan_print(setup):
    """Everything the card and the alert show a trader: direction, zone, levels and grade."""
    zone = setup.zone
    return (setup.state, setup.bias, setup.bias_score, zone and zone.id, setup.entry, setup.stop,
            setup.targets, setup.grade, tuple((c.key, c.ok) for c in setup.checks))


def test_plan_at_a_cut_matches_the_plan_seen_live(sim_bars):
    """The card at time t, built during a full run, equals the card built from only the bars before t."""
    from obscan.insights import build_setup

    cuts = [sim_bars[int(len(sim_bars) * f)].start for f in (0.35, 0.6, 0.85)]
    scanner = Scanner(["AAA", "BBB"], ScannerConfig())
    seen = {}
    for b in sim_bars:
        for cut in cuts:
            if cut not in seen and b.start >= cut:
                seen[cut] = {s: plan_print(build_setup(e)) for s, e in scanner.engines.items()}
        scanner.handle(b)
    assert any(p[3] is not None for snap in seen.values() for p in snap.values()), "fixture should plan"
    for cut in cuts:
        prefix, _ = run([b for b in sim_bars if b.start < cut])
        assert {s: plan_print(build_setup(e)) for s, e in prefix.engines.items()} == seen[cut]


def test_live_calibration_has_no_look_ahead():
    """Graded plan touches and their outcomes on earlier days do not change when later days are added.

    ``edge`` is left out on purpose: its random-entry baseline pools the same minute from every day
    in the sample, so it is a property of the whole sample, not of the signal at the time.
    """
    from obscan.calibrate import collect
    from obscan.timeutil import ist_day

    symbols = ["AAA", "BBB", "CCC"]
    bars = SimulatedFeed(symbols=symbols, seed=4, warmup_days=0).bars(6)
    days = sorted({ist_day(b.start) for b in bars})
    key = lambda t: (t.day, tuple(sorted(t.checks.items())), t.grade, round(t.r, 9), round(t.risk_bps, 9))  # noqa: E731
    full = [key(t) for t in collect(bars, symbols, live=True)]
    assert full, "fixture should produce graded plan touches"
    for cut_day in days[2:5]:
        prefix = [key(t) for t in collect([b for b in bars if ist_day(b.start) < cut_day], symbols, live=True)]
        assert prefix == [k for k in full if k[0] < cut_day]
