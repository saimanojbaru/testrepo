import pytest

from obscan.protocol import LOOKS, REGISTERED, REGISTERED_DAY, counts, forward_status, judge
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
    st = forward_status([], outcomes, "futures", cost_bps=10.0)  # 10 bps on a 100 bps stop = 0.1R
    assert st.n == 4 and st.mean == pytest.approx(0.9)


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
    assert st.text.endswith("1 of 4 grade-A trades had no option quote and are left out.")
    full = forward_status(opt[:3], stock[:3], "options")
    assert full.coverage == (3, 3) and "no option quote" not in full.text
    none_priced = forward_status([], stock, "options")
    assert none_priced.coverage == (0, 4) and "4 of 4 grade-A trades had no option quote" in none_priced.text
    futures = forward_status([], stock, "futures", cost_bps=10.0)
    assert futures.coverage is None and futures.as_dict()["coverage"] is None
