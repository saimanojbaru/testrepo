import math

import pytest

from obscan.evaluate import EvalConfig, evaluate, simulate_trade, summarize
from obscan.feeds.simulator import SimulatedFeed
from obscan.models import Direction
from tests.helpers import bar, ts

CLOSE_MIN = 15 * 60 + 30
CFG = EvalConfig(rr=2.0)


def minutes(rows, start=(0, 10, 0)):
    d, h, mi = start
    return [bar(ts(d, h, mi) + 60 * i, *row) for i, row in enumerate(rows)]


def test_win_when_target_hit_after_entry_bar():
    bars = minutes([(100, 100.5, 99.5, 100), (100, 101, 99.8, 100.9), (100.9, 102.2, 100.8, 102)])
    _, r, outcome = simulate_trade(bars, 0, Direction.BULL, 100, 99, 102, CFG, CLOSE_MIN, True)
    assert (r, outcome) == (2.0, "win")


def test_target_on_entry_bar_is_not_counted_but_stop_is():
    bars = minutes([(100, 102.5, 99.5, 100), (100, 100.2, 99.6, 100)])
    _, r, outcome = simulate_trade(bars, 0, Direction.BULL, 100, 99, 102, CFG, CLOSE_MIN, True)
    assert outcome == "timeout" and r == 0.0
    bars = minutes([(100, 100.5, 98.9, 99.5)])
    assert simulate_trade(bars, 0, Direction.BULL, 100, 99, 102, CFG, CLOSE_MIN, True)[2] == "loss"


def test_stop_and_target_in_same_bar_counts_as_loss():
    bars = minutes([(100, 100, 100, 100), (100, 102.5, 98.5, 101)])
    _, r, outcome = simulate_trade(bars, 0, Direction.BULL, 100, 99, 102, CFG, CLOSE_MIN, True)
    assert (r, outcome) == (-1.0, "loss")


def test_short_trade_mirror():
    bars = minutes([(100, 100.2, 99.9, 100), (100, 100.1, 97.9, 98)])
    _, r, outcome = simulate_trade(bars, 0, Direction.BEAR, 100, 101, 98, CFG, CLOSE_MIN, True)
    assert (r, outcome) == (2.0, "win")


def test_exit_before_session_close_and_next_day_is_not_used():
    rows = [(100, 100.4, 99.6, 100.5)] * 6
    bars = minutes(rows, start=(0, 15, 20)) + minutes([(105, 106, 104, 105)], start=(1, 9, 15))
    exit_ts, r, outcome = simulate_trade(bars, 0, Direction.BULL, 100, 99, 102, CFG, CLOSE_MIN, True)
    assert outcome == "timeout"
    assert exit_ts <= ts(0, 15, 25)
    assert r == pytest.approx(0.5)


def test_max_hold_limits_trade_length():
    bars = minutes([(100, 100.4, 99.6, 100.2)] * 10)
    exit_ts, _, outcome = simulate_trade(bars, 0, Direction.BULL, 100, 99, 102,
                                         EvalConfig(max_hold_min=3), CLOSE_MIN, True)
    assert outcome == "timeout" and exit_ts == bars[2].end


def test_summarize_statistics():
    s = summarize("x", [2.0, -1.0, -1.0, 2.0])
    assert s.n == 4 and s.win_rate == 0.5 and s.avg_r == 0.5
    assert s.se_r == pytest.approx(math.sqrt(3.0) / 2)
    assert summarize("empty", []).n == 0
    assert summarize("one", [1.0]).se_r == 0.0
    assert "n=0" in summarize("empty", []).line()


@pytest.fixture(scope="module")
def random_walk_report():
    symbols = [f"R{i}" for i in range(6)]
    bars = SimulatedFeed(symbols=symbols, seed=21, warmup_days=0, profile="random_walk").bars(12)
    return evaluate(bars, symbols)


def test_random_walk_shows_no_edge(random_walk_report):
    """Control group: on a driftless random walk no zone can have an edge. If this fails,
    the evaluator (or the engine) is leaking future information."""
    rep = random_walk_report
    assert rep.zones.n > 150
    edge = rep.zones.avg_r - rep.baseline.avg_r
    assert abs(edge) < 3 * math.hypot(rep.zones.se_r, rep.baseline.se_r)
    assert "edge" in rep.text()
    data = rep.as_dict()
    assert data["zones"]["n"] == rep.zones.n and len(data["trades"]) == rep.zones.n
    assert sum(s.n for s in rep.by_score) == rep.zones.n
    assert sum(s.n for s in rep.by_direction) == rep.zones.n


def test_min_score_filters_trades(random_walk_report):
    symbols = [f"R{i}" for i in range(6)]
    bars = SimulatedFeed(symbols=symbols, seed=21, warmup_days=0, profile="random_walk").bars(12)
    filtered = evaluate(bars, symbols, cfg=EvalConfig(min_score=60))
    assert filtered.zones.n < random_walk_report.zones.n
    assert all(t.score >= 60 for t in filtered.trades)


def test_small_sample_verdict():
    bars = SimulatedFeed(symbols=["A"], seed=2, warmup_days=0).bars(1)
    assert "not enough trades" in evaluate(bars, ["A"]).text()
