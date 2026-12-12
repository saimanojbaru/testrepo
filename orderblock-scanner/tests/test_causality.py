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
