"""Each trading idea in plain words (0.23.0): what to buy or sell, when to get in and out, the stop rule and the size,
for the registered rules, today's rows in every state, and the two shadow experiments at NIFTY's price now."""

from __future__ import annotations

from obscan.howto import row_how, rule_how, shadow_how


def test_each_rule_says_the_side_the_entry_window_the_exit_no_stop_and_the_size() -> None:
    short = rule_how("results_short", "₹2,00,000", 5)
    assert short.startswith("Sell short in the pre-open: order between 09:00 and 09:07, filled at the auction price "
                            "at about 09:08: an intraday short, or sell the stock future. Buy back at the 15:14 close")
    assert short.endswith("No stop-loss: none was tested. Size ₹2,00,000 a trade, at most 5 a day.")
    buy = rule_how("gap_fade", "₹2,00,000", 5)
    assert buy.startswith("Buy in the pre-open") and "Sell at the 15:14 close (the last price before 15:15)." in buy


def row(**changes) -> dict:
    base = {"symbol": "DRREDDY", "side": "Buy", "state": "watch", "entry": None, "ref": 1240.5, "entry_time": None,
            "exit": None, "exit_time": None, "note": "", "early": True, "seen": "09:03"}
    return {**base, **changes}


def test_an_idea_to_enter_names_the_stock_the_window_the_exit_and_the_shares() -> None:
    assert row_how(row(), "₹2,00,000", 200_000.0) == (
        "Buy DRREDDY in the pre-open: order between 09:00 and 09:07, filled at the auction price at about 09:08. "
        "Sell it at the 15:14 close (the last price before 15:15). No stop-loss: none was tested. Size ₹2,00,000, "
        "about 161 shares at ₹1,240.50.")
    short = row_how(row(side="Sell"), "₹2,00,000", 200_000.0)
    assert short.startswith("Sell DRREDDY in the pre-open") and "(an intraday short, or sell the stock future)" in short
    assert "Buy it back at the 15:14 close" in short
    assert row_how(row(ref=None), "₹2,00,000", 200_000.0).endswith("Size ₹2,00,000.")  # no price yet, no shares


def test_a_late_idea_says_it_cannot_be_entered_as_tested() -> None:
    late = row_how(row(early=False, seen="09:09"), "₹2,00,000", 200_000.0)
    assert late == ("Buy DRREDDY: seen at 09:09, after the pre-open stopped taking orders, so it cannot be entered at "
                    "the auction price as tested. Paper traded apart.")


def test_an_open_or_closed_trade_says_what_was_done_and_when() -> None:
    open_ = row_how(row(state="open", entry=1238.0, entry_time="09:08"), "₹2,00,000", 200_000.0)
    assert open_.startswith("Bought DRREDDY at ₹1,238.00 at 09:08. Sell it at the 15:14 close")
    assert open_.endswith("Size ₹2,00,000, about 161 shares at ₹1,238.00.")
    shut = row_how(row(side="Sell", state="closed", entry=1238.0, entry_time="09:08", exit=1221.4, exit_time="15:14"),
                   "₹2,00,000", 200_000.0)
    assert shut == "Sold short DRREDDY at ₹1,238.00 at 09:08; bought back at ₹1,221.40 at 15:14."


def test_a_dropped_or_missed_idea_says_why_not() -> None:
    assert row_how(row(state="dropped", note="NIFTY opened 0.30% down"), "₹2,00,000", 2e5) == (
        "Not traded: NIFTY opened 0.30% down.")
    assert row_how(row(state="dropped"), "₹2,00,000", 2e5) == (
        "Not traded: the auction price no longer kept the rule.")
    assert row_how(row(state="missed"), "₹2,00,000", 2e5) == "Missed: the auction price was not seen."


def experiment(key: str, **changes) -> dict:
    base = {"key": key, "pending": False, "window": "04 Jan 15:20", "expiry": "05 Jan"}
    return {**base, **changes}


def test_the_skew_buy_says_its_window_its_choice_its_size_and_the_strikes_at_niftys_price() -> None:
    wing = shadow_how(experiment("wing_ratio", window="05 Jan 12:01-14:51"), 26012.4)
    assert wing.startswith("On 05 Jan, NIFTY's expiry day, every 5 minutes from 12:01 to 14:51:")
    assert "Size Rs 25,000 of premium, in whole lots of 65. Sell 45 minutes after the fill, by 15:14 at the latest. " \
           "No stop-loss: none was tested." in wing
    assert wing.endswith("With NIFTY at 26,012 now: the 25900 call or the 26100 put.")  # K = 26000


def test_the_range_trade_says_its_four_legs_its_size_and_exit_and_the_strikes_at_niftys_price() -> None:
    condor = shadow_how(experiment("eve_condor"), 26037.6)  # K = 26050
    assert condor.startswith("At 04 Jan 15:20, the session before the 05 Jan expiry: sell the call 100 points above "
                             "and the put 100 points below the money, and buy the call and the put 500 points out")
    assert "whole lots of 65 keeping (400 minus the credit) x quantity at or under 10% of the Rs 10 lakh paper " \
           "capital, about 4 lots." in condor
    assert "else at 15:20. No other stop." in condor
    assert condor.endswith("With NIFTY at 26,038 now: sell the 26150 call and the 25950 put, buy the 26550 call and "
                           "the 25550 put.")
    assert "With NIFTY" not in shadow_how(experiment("eve_condor"), None)  # no price yet: the rule alone


def test_a_pending_experiment_trades_nothing() -> None:
    assert shadow_how(experiment("wing_ratio", pending=True), 26000.0) == (
        "Rules pending from the research thread: nothing is traded.")
