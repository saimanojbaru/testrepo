import pytest

from obscan.costs import after_costs, break_even_stop_bps, charges, round_trip_bps, stop_bps
from obscan.evidence import GRADE_EDGE_R


def test_futures_charges_by_hand():
    # Rs 10 lakh bought and sold: STT 0.02% on the sell, exchange 0.00173% and SEBI 0.0001% on both,
    # stamp 0.002% on the buy, Rs 20 an order, GST 18% on brokerage, exchange and SEBI fees.
    v = 1_000_000.0
    fees = 0.0000173 * 2 * v + 0.000001 * 2 * v
    expected = 40 + fees + 0.18 * (40 + fees) + 0.0002 * v + 0.00002 * v
    assert charges("futures", v, v) == pytest.approx(expected)


def test_cash_brokerage_is_the_lower_of_rs20_and_003pct():
    small = charges("cash", 10_000, 10_000)  # 0.03% of 10k = Rs 3 an order
    big = charges("cash", 1_000_000, 1_000_000)  # capped at Rs 20 an order
    fees = 0.0000297 * 20_000 + 0.000001 * 20_000
    assert small == pytest.approx(6 + fees + 0.18 * (6 + fees) + 0.00025 * 10_000 + 0.00003 * 10_000)
    assert big == pytest.approx(
        40 + 0.0000297 * 2e6 + 0.000001 * 2e6 + 0.18 * (40 + 0.0000297 * 2e6 + 0.000001 * 2e6)
        + 0.00025 * 1e6 + 0.00003 * 1e6)


def test_round_trip_in_bps_includes_a_typical_spread():
    assert round_trip_bps("futures", 1_000_000) == pytest.approx(4.10, abs=0.01)
    assert round_trip_bps("cash", 500_000) == pytest.approx(5.47, abs=0.01)
    assert round_trip_bps("futures", 2_000_000) < round_trip_bps("futures", 1_000_000)  # brokerage is flat
    with pytest.raises(ValueError, match="options are priced per contract"):
        round_trip_bps("options", 1_000_000)
    with pytest.raises(ValueError, match="positive"):
        round_trip_bps("cash", 0)


def test_after_costs_sets_each_instrument_against_the_stop():
    out = after_costs("A", 1000.0, 997.6, 500_000)  # a 24 bps stop, grade A's typical
    assert out["edge_r"] == GRADE_EDGE_R["A"] and out["stop_bps"] == pytest.approx(24.0)
    fut, cash = out["rows"]["futures"], out["rows"]["cash"]
    assert fut["cost_r"] == pytest.approx(4.10 / 24, abs=0.002) and fut["net_r"] < 0 and cash["net_r"] < fut["net_r"]
    wide = after_costs("A", 1000.0, 995.0, 500_000)  # a 50 bps stop: costs take far less of the edge
    assert wide["rows"]["futures"]["net_r"] > 0
    priced = after_costs("A", 1000.0, 997.6, 500_000, {"cost_r": 0.4, "label": "X CE", "practice": True})
    assert priced["rows"]["options"]["net_r"] == pytest.approx(GRADE_EDGE_R["A"] - 0.4)
    assert priced["rows"]["options"]["basis"] == "practice quote"
    assert after_costs(None, 1000.0, 997.6, 500_000)["rows"] == {}
    assert after_costs("A", 1000.0, 1000.0, 500_000)["rows"] == {}
    assert stop_bps(0, 1) == 0.0


def test_break_even_stop():
    assert break_even_stop_bps("A", "futures", 1_000_000) == pytest.approx(4.10 / GRADE_EDGE_R["A"], abs=0.1)
    assert break_even_stop_bps("A", "cash", 500_000) > break_even_stop_bps("A", "futures", 1_000_000)
    assert break_even_stop_bps("Z", "futures", 1_000_000) is None
    assert break_even_stop_bps("A", "options", 1_000_000) is None


def test_instrument_cost_bps_matches_the_cost_rows_and_is_zero_for_options():
    from obscan.costs import instrument_cost_bps

    rows = after_costs("A", 100.0, 99.0, 500_000)["rows"]
    assert instrument_cost_bps("futures", 500_000) == rows["futures"]["cost_bps"]
    assert instrument_cost_bps("cash", 500_000) == rows["cash"]["cost_bps"]
    assert instrument_cost_bps("options", 500_000) == 0.0
