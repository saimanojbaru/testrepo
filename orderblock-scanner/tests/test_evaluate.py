import math

import pytest

from obscan.evaluate import EvalConfig, clustered_se, evaluate, planned_trade, simulate_trade, summarize, two_way_se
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


def test_close_entry_skips_the_touching_bar():
    # The touching bar dips to the stop: an edge fill counts that as a loss, but someone
    # acting on the alert enters at the close, after that dip, so it cannot stop them out.
    bars = minutes([(100.5, 100.6, 98.9, 100.2), (100.2, 102.8, 100.1, 102.7)])
    edge = planned_trade(bars, 0, "X", Direction.BULL, 100, 99, None, EvalConfig(entry="edge"), CLOSE_MIN)
    close = planned_trade(bars, 0, "X", Direction.BULL, 100.2, 99, None, EvalConfig(entry="close"), CLOSE_MIN)
    assert edge.outcome == "loss"
    assert close.outcome == "win" and close.r == pytest.approx((close.target - 100.2) / 1.2)


def test_costs_come_off_in_r():
    # 5 bps of a 100 entry is 0.05; with 1.0 of risk that is 0.05R off a 2R win.
    bars = minutes([(100, 100.5, 99.5, 100), (100, 102.5, 99.8, 102.2)])
    trade = planned_trade(bars, 0, "X", Direction.BULL, 100, 99, None, EvalConfig(cost_bps=5), CLOSE_MIN)
    assert trade.r == pytest.approx(2.0 - 0.05)


def test_card_target_win_pays_the_distance_not_the_rr():
    bars = minutes([(100, 100.5, 99.5, 100), (100, 101.6, 99.8, 101.5)])
    trade = planned_trade(bars, 0, "X", Direction.BULL, 100, 99, 101.5, CFG, CLOSE_MIN)
    assert (trade.outcome, trade.r) == ("win", pytest.approx(1.5))


def test_gap_through_stop_gives_no_trade():
    bars = minutes([(98, 98.5, 97.5, 98)])
    assert planned_trade(bars, 0, "X", Direction.BULL, 98.0, 99, None, EvalConfig(entry="close"), CLOSE_MIN) is None


def test_unknown_entry_rule_is_rejected():
    with pytest.raises(ValueError):
        EvalConfig(entry="open")


def test_clustered_se_by_hand():
    values = [1.0, 1.0, -1.0, -1.0]
    # Per trade: sd = sqrt(4/3), se = sd / 2.
    assert clustered_se(values, None) == pytest.approx(math.sqrt(4 / 3) / 2)
    # Two days, each internally identical: cluster sums are 2 and -2 around a mean of 0,
    # so se = sqrt((4 + 4) * 2 / 1) / 4 = 1.0, double the naive figure.
    assert clustered_se(values, [1, 1, 2, 2]) == pytest.approx(1.0)
    # Offsetting trades inside each day cancel, so the clustered error is zero.
    assert clustered_se(values, [1, 2, 1, 2]) == pytest.approx(0.0)
    assert clustered_se([1.0, 2.0], [7, 7]) == 0.0  # one cluster: no estimate


def test_two_way_se_counts_shocks_shared_by_a_day_and_by_a_stock():
    # 3 days x 3 stocks, two trades in each cell: a day effect, a stock effect and +-0.5 inside the cell.
    values, days, stocks = [], [], []
    for i, d in enumerate((1.0, 0.0, -1.0)):
        for j, s in enumerate((1.0, 0.0, -1.0)):
            for e in (0.5, -0.5):
                values.append(d + s + e)
                days.append(i)
                stocks.append(f"S{j}")
    # By hand: day and stock variances of the mean 1/3 each, day x stock 1/6, so 1/3 + 1/3 - 1/6 = 1/2.
    assert clustered_se(values, days) == pytest.approx(math.sqrt(1 / 3))
    assert two_way_se(values, days, stocks) == pytest.approx(math.sqrt(0.5))


def test_two_way_se_is_never_below_either_one_way_error():
    values, days, stocks = [1.0, 1.0, -1.0, -1.0], [1, 2, 1, 2], ["X", "X", "Y", "Y"]
    # Offsetting inside each day (one-way 0), identical inside each stock (one-way 1.0): the formula alone
    # gives sqrt(2/3); the floor keeps the larger one-way error.
    assert clustered_se(values, days) == pytest.approx(0.0)
    assert clustered_se(values, stocks) == pytest.approx(1.0)
    assert two_way_se(values, days, stocks) == pytest.approx(1.0)
    assert two_way_se([1.0], [1], ["X"]) == 0.0


def test_close_entry_random_walk_control():
    """The no-edge control must also hold when entering at the bar close."""
    symbols = [f"R{i}" for i in range(6)]
    bars = SimulatedFeed(symbols=symbols, seed=21, warmup_days=0, profile="random_walk").bars(12)
    rep = evaluate(bars, symbols, None, EvalConfig(entry="close", cost_bps=3))
    assert rep.entry == "close" and rep.cost_bps == 3
    assert rep.edge.n == rep.zones.n > 150
    assert abs(rep.edge.avg_r) < 3 * rep.edge.se_r
    data = rep.as_dict()
    assert data["entry"] == "close" and data["edge"]["n"] == rep.edge.n
    assert "clustered by day" in rep.text()
