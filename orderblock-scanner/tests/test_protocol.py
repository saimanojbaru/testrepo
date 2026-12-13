import pytest

from obscan.evaluate import two_way_se
from obscan.protocol import LOOKS, MAX_MISSING_QUOTES, REGISTERED, REGISTERED_DAY, counts, forward_status, judge
from tests.helpers import BASE_DAY, ts

REG = REGISTERED_DAY - BASE_DAY + 1  # the Monday after registration, as a day offset


def days_for(n, per_day=3):
    return [i // per_day for i in range(n)]


def test_before_the_first_look_it_only_counts():
    assert judge([], []).decision == "continue" and "no grade-A trade" in judge([], []).text
    st = judge([2.0] * 74, days_for(74))
    assert st.decision == "continue" and st.next_look == LOOKS[0] and st.look is None
    assert st.as_dict()["registered"] == REGISTERED


def test_a_clear_loser_stops_for_futility_at_the_first_look():
    values = [-1.0, -1.0, 2.0, -1.0, -1.0] * 15  # mean -0.4R
    st = judge(values, days_for(len(values)))
    assert st.decision == "futility" and st.look == 75 and "upper bound below zero" in st.text


def test_success_needs_a_very_high_bar_at_early_looks():
    values = [2.0, 2.0, -1.0] * 25  # mean +1.0R
    assert judge(values, days_for(75)).decision == "success"
    modest = [2.0, -1.0, -1.0, -1.0, 2.0, -1.0, 0.5, -0.2] * 19  # mean about +0.04R: no decision
    st = judge(modest, days_for(len(modest)))
    assert st.decision == "continue" and st.look == 150 and st.next_look == 225


def test_three_hundred_trades_without_a_decision_is_inconclusive():
    values = [2.0, -1.0, -1.0, 2.0, -1.0, -1.0, 0.2] * 43  # mean about +0.03R
    st = judge(values[:301], days_for(301))
    assert st.decision == "inconclusive" and st.look == 300 and st.next_look is None


def test_forward_status_options_uses_option_rows_and_futures_subtracts_costs():
    opt = [{"alert_ts": ts(REG, 13, i), "grade": "A", "r": -1.0} for i in range(3)]
    opt += [{"alert_ts": ts(REG, 14, 0), "grade": "B", "r": 5.0}, {"alert_ts": ts(REG, 14, 1), "grade": "A", "r": None}]
    st = forward_status(opt, [], "options")
    assert st.n == 3 and st.mean == -1.0
    outcomes = [{"alert_ts": ts(REG, 13, i), "grade": "A", "r": 1.0, "entry": 100.0, "stop": 99.0} for i in range(4)]
    # 10 bps on a 100 bps stop = 0.1R; futures also pay a Rs 0.01 tick each way on a Rs 1 risk = 0.02R.
    st = forward_status([], outcomes, "futures", cost_bps=10.0)
    assert st.n == 4 and st.mean == pytest.approx(0.88)
    assert forward_status([], outcomes, "cash", cost_bps=10.0).mean == pytest.approx(0.9)


def test_practice_rows_and_rows_before_registration_never_count():
    real = {"alert_ts": ts(REG, 13, 0), "grade": "A", "r": 1.0}
    assert counts(real) and REGISTERED == "2026-12-13"
    assert not counts({**real, "practice": True})
    assert not counts({**real, "alert_ts": ts(REG - 2, 13, 0)})  # Friday 11 Dec: before the registration
    assert not counts({**real, "grade": "B"}) and not counts({**real, "r": None})
    st = forward_status([real, {**real, "practice": True}, {**real, "alert_ts": ts(0, 13, 0)}], [], "options")
    assert st.n == 1


def test_options_status_says_how_many_grade_a_trades_had_no_option_result():
    stock = [{"alert_ts": ts(REG, 13, i), "grade": "A", "r": 1.0, "entry": 100.0, "stop": 99.0} for i in range(4)]
    opt = [{"alert_ts": ts(REG, 13, i), "grade": "A", "r": -1.0} for i in range(3)]
    opt.append({"alert_ts": ts(REG, 13, 3), "grade": "A", "r": None, "error": "no quote at the entry or the exit"})
    st = forward_status(opt, stock, "options")
    assert st.n == 3 and st.coverage == (3, 4)
    assert st.as_dict()["coverage"] == {"priced": 3, "trades": 4}
    assert "1 of 4 grade-A trades had no option quote and are left out." in st.text
    full = forward_status(opt[:3], stock[:3], "options")
    assert full.coverage == (3, 3) and "no option quote" not in full.text
    none_priced = forward_status([], stock, "options")
    assert none_priced.coverage == (0, 4) and "4 of 4 grade-A trades had no option quote" in none_priced.text
    futures = forward_status([], stock, "futures", cost_bps=10.0)
    assert futures.coverage is None and futures.as_dict()["coverage"] is None


def test_two_way_clustering_stops_one_lucky_stock_from_proving_the_edge():
    # Every day one stock wins 1R and another loses 0.5R: by day the result looks certain (+0.25R, no
    # day-to-day variation), but it all rests on one stock.
    values = [1.0, -0.5] * 40
    days = [i // 2 for i in range(80)]
    stocks = ["W", "L"] * 40
    assert judge(values, days).decision == "success"
    st = judge(values, days, stocks)
    assert st.decision == "continue" and st.look == 75
    assert st.se == pytest.approx(two_way_se(values, days, stocks), abs=1e-4)


def grade_a_trades(n, missing_every=None, value=lambda i: 1.0):
    """n grade-A stock outcomes, six a day from 13:00, and their option rows (every ``missing_every``-th
    pattern position without a quote)."""
    stock, opt = [], []
    for i in range(n):
        alert = ts(REG + i // 6, 13 + i % 6 // 3, i % 3 * 10)
        row = {"alert_ts": alert, "grade": "A", "symbol": f"S{i % 9}", "entry": 100.0, "stop": 99.0}
        stock.append({**row, "r": 1.0 if i % 2 else -0.5})
        missing = missing_every is not None and i % missing_every[0] in missing_every[1]
        opt.append({**row, "r": None if missing else value(i), "iv": 18.0 if i % 2 else 27.0})
    return stock, opt


def test_options_with_more_than_a_quarter_of_quotes_missing_cannot_succeed():
    assert MAX_MISSING_QUOTES == 0.25
    # 420 grade-A trades, two in every seven without an option quote (29%): the 300 priced ones win clearly.
    stock, opt = grade_a_trades(420, (7, (0, 3)), value=lambda i: 2.0 if i % 5 else -1.0)
    st = forward_status(opt, stock, "options")
    assert st.n == 300 and st.mean > 1.0
    assert st.decision == "inconclusive" and st.look == 300
    assert "no option quote" in st.text and "25%" in st.text
    # With one in ten missing, the same results stop for success at the first look.
    stock, opt = grade_a_trades(84, (10, (0,)), value=lambda i: 2.0 if i % 5 else -1.0)
    assert forward_status(opt, stock, "options").decision == "success"


def test_missing_quotes_never_block_a_futility_stop():
    stock, opt = grade_a_trades(120, (7, (0, 3)), value=lambda i: -1.0 if i % 5 else 0.5)
    st = forward_status(opt, stock, "options")
    assert st.decision == "futility" and st.look == 75


def test_options_status_reports_the_stock_result_of_every_trade_as_intent_to_treat():
    stock, opt = grade_a_trades(14, (7, (0, 3)), value=lambda i: -1.0)
    st = forward_status(opt, stock, "options")
    itt = st.as_dict()["itt"]
    assert itt["n"] == 14 and itt["mean"] == pytest.approx(0.25) and itt["missing"] == 4
    # The trades without a quote are positions 0, 3, 7, 10: stock R -0.5, 1.0, 1.0, -0.5.
    assert itt["missing_mean"] == pytest.approx(0.25)
    assert "intent to treat" in st.text
    assert forward_status([], stock, "futures").as_dict()["itt"] is None


def test_forward_status_breaks_results_down_by_the_registered_subgroups():
    stock, opt = grade_a_trades(12, value=lambda i: 1.0 if i % 2 else -1.0)
    groups = forward_status(opt, stock, "options").as_dict()["subgroups"]
    assert set(groups["time"]) == {"13:00-14:00", "14:00-15:00"}
    assert groups["time"]["13:00-14:00"]["n"] == 6
    assert groups["iv"]["15-20%"] == {"n": 6, "mean": 1.0} and groups["iv"]["25-30%"] == {"n": 6, "mean": -1.0}
    futures = forward_status([], stock, "futures").as_dict()["subgroups"]
    assert "iv" not in futures and futures["time"]["14:00-15:00"]["n"] == 6
