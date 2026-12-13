import pytest

from obscan.costs import after_costs, break_even_stop_bps, charges, round_trip_bps, slippage_bps, stop_bps, tick_size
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
    # Futures: 4.10 bps of charges and spread, plus a Rs 0.10 tick each way at Rs 1,000 (2 bps).
    assert fut["cost_r"] == pytest.approx(6.10 / 24, abs=0.002) and fut["net_r"] < 0 and cash["net_r"] < 0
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
    # The futures row adds the tick a fill at the plan's price (Rs 0.01 twice at Rs 100: 2 bps).
    assert instrument_cost_bps("futures", 500_000) + 2.0 == pytest.approx(rows["futures"]["cost_bps"])
    assert instrument_cost_bps("cash", 500_000) == rows["cash"]["cost_bps"]
    assert instrument_cost_bps("options", 500_000) == 0.0


def test_tick_size_follows_the_exchange_price_bands():
    # NSE's bands, as its contract list shows them for stock futures (98 of 99 matched at their last price).
    assert tick_size(120.0) == 0.01 and tick_size(249.99) == 0.01
    assert tick_size(250.0) == 0.05 and tick_size(999.95) == 0.05
    assert tick_size(1_000.0) == 0.10 and tick_size(4_999.0) == 0.10
    assert tick_size(5_000.0) == 0.50 and tick_size(10_000.0) == 1.00 and tick_size(25_000.0) == 5.00


def test_futures_pay_one_tick_a_fill_beyond_the_quoted_spread():
    # A Rs 0.10 tick at Rs 2,000, paid going in and coming out: Rs 0.20, 1 bp of the position.
    assert slippage_bps("futures", 2_000.0) == pytest.approx(1.0)
    assert slippage_bps("cash", 2_000.0) == 0.0  # cash fills on the price the plan is judged on
    assert slippage_bps("futures", 0.0) == 0.0
    rows = after_costs("A", 2_000.0, 1_990.0, 500_000)["rows"]  # a 50 bps stop
    assert rows["futures"]["cost_bps"] == pytest.approx(round_trip_bps("futures", 1_000_000) + 1.0, abs=0.01)
    assert rows["cash"]["cost_bps"] == pytest.approx(round_trip_bps("cash", 500_000), abs=0.01)
    assert "tick" in rows["futures"]["basis"]
