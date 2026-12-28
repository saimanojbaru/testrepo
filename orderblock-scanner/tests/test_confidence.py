"""The trading ideas' evidence and confidence grade (0.23.0): the figures exactly as the research thread reported
them, "not reported" never counted as passed, the grade by its fixed rule, today's fit, and the forward test shown as a
running estimate that never moves the grade."""

from __future__ import annotations

import itertools
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from obscan import confidence
from obscan.confidence import (
    CHECKS,
    EXPERIMENTAL,
    FAIL,
    GRADE_RULE,
    HIGH,
    MEDIUM,
    NOT_REPORTED,
    PASS,
    RESEARCH,
    THIN_TRADES,
    UNKNOWN,
    Period,
    Research,
    evidence,
    expiry_tuesday,
    figure,
    grade,
    mark,
    registered_fit,
    registered_forward,
    shadow_fit,
    shadow_forward,
)
from tests.test_strategydesk import _imports

CHECK_KEYS = [key for key, _short, _means in CHECKS]


def day_of(y: int, m: int, d: int) -> int:
    return (date(y, m, d) - date(1970, 1, 1)).days


def proven(**changes) -> Research:
    """A registered idea with everything the rule asks for: both periods positive, every check passed, 455 trades."""
    base = Research("TEST", "bps", (Period("a", 74.0), Period("b", 68.0, 455)),
                    {key: (True, "") for key in CHECK_KEYS})
    return replace(base, **changes)


INSIDE = [mark(PASS, "inside the rule")]


# ----- the figures ---------------------------------------------------------------------------------------------------
def test_figures_are_shown_exactly_and_a_missing_one_says_not_reported() -> None:
    assert figure(74.0, "bps") == "+74 bps" and figure(9.2, "% of premium") == "+9.2% of premium"
    assert figure(-3.5, "bps") == "−3.5 bps" and figure(0.0, "bps") == "+0 bps"
    assert figure(None, "bps") == NOT_REPORTED == "not reported"


def test_the_research_figures_are_the_ones_the_thread_reported_and_nothing_more() -> None:
    def nets(key: str) -> list[float | None]:
        return [p.net for p in RESEARCH[key].periods]

    assert nets("results_short") == [74.0, 68.0] and RESEARCH["results_short"].periods[1].trades == 455
    assert nets("gap_fade") == [40.0, 20.0] and RESEARCH["gap_fade"].periods[1].trades is None
    assert nets("wing_ratio") == [9.2, 10.4] and RESEARCH["wing_ratio"].unit == "% of premium"
    assert nets("eve_condor") == [None, None]  # +5.55% of the maximum loss, not split by period: in its note
    assert "+5.55% of the maximum loss" in RESEARCH["eve_condor"].note
    assert all(p.win_pct is None for r in RESEARCH.values() for p in r.periods)  # no win rate was reported
    assert {k: {c: v[0] for c, v in r.checks.items()} for k, r in RESEARCH.items() if r.checks} == {
        "wing_ratio": {"t_stat": False, "slow_fill": None},
        "eve_condor": {"t_stat": False, "other_market": False}}
    assert [k for k, r in RESEARCH.items() if r.shadow] == ["wing_ratio", "eve_condor"]
    assert [r.code for r in RESEARCH.values()] == ["S2_G", "S1b, long only", "SHADOW_WING_RATIO",
                                                   "SHADOW_EVE_CONDOR"]


# ----- the grade -----------------------------------------------------------------------------------------------------
def test_high_needs_both_periods_every_check_the_sample_and_today_and_anything_less_is_medium_or_experimental() -> None:
    assert grade(proven(), INSIDE)["grade"] == HIGH
    one_unreported = proven(checks={**proven().checks, "placebo": (None, "")})
    assert grade(one_unreported, INSIDE)["grade"] == MEDIUM  # not reported never counts as passed
    one_failed = proven(checks={**proven().checks, "bootstrap": (False, "")})
    assert grade(one_failed, INSIDE)["grade"] == MEDIUM
    thin = proven(periods=(Period("a", 74.0), Period("b", 68.0, THIN_TRADES - 1)))
    assert grade(thin, INSIDE)["grade"] == MEDIUM
    assert grade(proven(), [])["grade"] == MEDIUM  # today not known yet: the rule's card before any idea
    assert grade(proven(), [mark(UNKNOWN, "x")])["grade"] == MEDIUM
    assert grade(proven(), [mark(PASS, "x"), mark(FAIL, "gap too big")])["grade"] == EXPERIMENTAL
    flat = proven(periods=(Period("a", 74.0), Period("b", 0.0, 455)))
    assert grade(flat, INSIDE)["grade"] == EXPERIMENTAL
    unsplit = proven(periods=(Period("a"), Period("b", None, 455)))
    assert grade(unsplit, INSIDE)["grade"] == EXPERIMENTAL


@pytest.mark.parametrize("shadow", [False, True])
def test_the_grade_is_the_written_rule_for_every_combination(shadow: bool) -> None:
    nets = {"positive": (74.0, 68.0), "one not positive": (74.0, -1.0), "not split": (None, None)}
    for (pnet, checks, trades, today) in itertools.product(
            nets, itertools.product((True, False, None), repeat=len(CHECK_KEYS)), (455, 20, None),
            (PASS, FAIL, UNKNOWN)):
        r = Research("T", "bps", (Period("a", nets[pnet][0]), Period("b", nets[pnet][1], trades)),
                     dict(zip(CHECK_KEYS, ((c, "") for c in checks), strict=True)), shadow=shadow)
        got = grade(r, [mark(today, "today")])
        both = pnet == "positive"
        if shadow or not both or today == FAIL:
            want = EXPERIMENTAL
        elif all(c is True for c in checks) and trades is not None and trades >= THIN_TRADES and today == PASS:
            want = HIGH
        else:
            want = MEDIUM
        assert got["grade"] == want, (pnet, checks, trades, today, shadow)
        assert [m["state"] for m in got["marks"]].count(FAIL) >= (1 if shadow else 0)


def test_a_shadow_idea_never_shows_above_experimental_even_with_perfect_figures() -> None:
    got = grade(proven(shadow=True), INSIDE)
    assert got["grade"] == EXPERIMENTAL
    assert got["marks"][0] == mark(FAIL, "In the shadow bucket: Experimental until it passes its own forward test")


def test_nothing_grades_high_tonight_the_registered_rules_are_medium_and_the_shadow_ones_experimental() -> None:
    perfect_day = [mark(PASS, "inside")]
    assert {k: grade(r, perfect_day)["grade"] for k, r in RESEARCH.items()} == {
        "results_short": MEDIUM, "gap_fade": MEDIUM, "wing_ratio": EXPERIMENTAL, "eve_condor": EXPERIMENTAL}
    marks = grade(RESEARCH["results_short"], perfect_day)["marks"]
    assert [m["state"] for m in marks] == [PASS, UNKNOWN, PASS, PASS]
    assert marks[0]["text"] == "Positive in both periods: +74 bps in 2022-24 and +68 bps in 2025-26, after costs"
    assert marks[1]["text"] == "Checks: 6 of 6 not reported" and marks[2]["text"] == "Sample: 455 trades in 2025-26"
    condor = grade(RESEARCH["eve_condor"], perfect_day)["marks"]
    assert condor[2] == mark(FAIL, "Checks: another market, significance failed; 4 not reported")
    assert condor[1] == mark(UNKNOWN, "Positive in both periods: not reported by period")


def test_the_grade_rule_shown_in_the_app_says_how_each_grade_is_reached() -> None:
    text = " ".join(GRADE_RULE)
    for words in ("High: positive after costs in both periods", "every check passed", "Medium:", "Experimental:",
                  "A shadow idea never shows above Medium", "Not reported never counts as passed",
                  f"under {THIN_TRADES} trades in 2025-26", "does not change the grade"):
        assert words in text
    assert "%" not in text.replace("5% level", "")  # reasons as ticks and crosses, never a made-up percentage


# ----- the evidence panel ------------------------------------------------------------------------------------------
def test_the_evidence_lists_both_periods_and_all_six_checks_and_says_not_reported() -> None:
    ev = evidence("results_short")
    assert ev["code"] == "S2_G" and "not re-measured" in ev["source"]
    assert ev["periods"] == [
        {"label": "2022-24 (rules picked)", "net": "+74 bps", "trades": NOT_REPORTED, "win": NOT_REPORTED},
        {"label": "2025-26 (untouched)", "net": "+68 bps", "trades": "455", "win": NOT_REPORTED}]
    assert [c["state"] for c in ev["checks"]] == [UNKNOWN] * 6
    assert ev["checks"][0]["text"].startswith("Deflated Sharpe, ") and ev["checks"][0]["text"].endswith(
        ": not reported")
    wing = evidence("wing_ratio")
    assert [c["state"] for c in wing["checks"]] == [UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, FAIL]
    assert wing["checks"][-1]["text"].endswith(": failed (t 1.88)")
    assert wing["checks"][3]["text"].endswith("not reported (the research expects +3% to +8% of premium once fills "
                                              "are slower)")
    assert wing["periods"][1]["net"] == "+10.4% of premium"
    assert evidence("eve_condor")["periods"][0]["net"] == NOT_REPORTED


# ----- today's fit -------------------------------------------------------------------------------------------------
def row(**changes) -> dict:
    base = {"rule": "results_short", "state": "watch", "gap_pct": 0.6, "nifty_pct": 0.1, "market_pct": -0.2,
            "value_cr": 120.0, "checked": True, "check_note": "", "base_1529": True, "early": True, "seen": "09:02",
            "fingerprint": "8531f2d9a3bd", "registered": True,
            "filings": [{"time": "28 Dec 19:00", "source": "NSE filings"}]}
    return {**base, **changes}


def test_a_results_short_inside_everything_tested_passes_every_mark() -> None:
    fit = registered_fit(row(), "a gap under 2%", 50.0)
    assert [m["state"] for m in fit] == [PASS] * 6
    assert fit[0]["text"] == "Inside the rule as tested: gap +0.6%, NIFTY +0.10%; it takes a gap under 2%"
    assert fit[1]["text"] == ("Traded ₹120 crore the session before; the research took stocks trading ₹50 crore or "
                              "more a day (a 20-day median)")
    assert fit[2]["text"].startswith("Results filed 28 Dec 19:00 (NSE filings): between 15:30")


def test_each_way_out_of_the_tested_range_is_a_cross_and_an_unseen_one_a_dash() -> None:
    def states(**changes) -> list[str]:
        return [m["state"] for m in registered_fit(row(**changes), "terms", 50.0)]

    assert states(state="dropped")[0] == FAIL
    assert states(value_cr=None)[1] == UNKNOWN and states(value_cr=12.0)[1] == FAIL
    assert states(filings=[])[2] == UNKNOWN
    assert states(checked=False, check_note="the filings were not read from 02:00 to 03:10")[3] == FAIL
    assert states(base_1529=False)[4] == FAIL and states(early=False)[5] == FAIL
    assert len(states(registered=False)) == 7 and states(registered=False)[6] == FAIL  # changed settings
    late = registered_fit(row(early=False, seen="09:09"), "terms", 50.0)[5]
    assert late["text"] == "Seen at 09:09, too late for the auction price the research entered at"


def test_a_gap_down_buy_reads_the_market_and_has_no_filing_line() -> None:
    fit = registered_fit(row(rule="gap_fade", gap_pct=-3.4, market_pct=-0.6, filings=[]), "a gap 2% to 8% down",
                         50.0)
    assert fit[0]["text"].startswith("Inside the rule as tested: gap -3.4%, the market -0.6%;")
    assert fit[2]["text"].startswith("No NSE filing from the company overnight") and len(fit) == 5


def test_an_expiry_is_weekly_as_tested_and_a_monthly_one_even_moved_by_a_holiday_is_flagged() -> None:
    assert shadow_fit(day_of(2027, 1, 5)) == [mark(PASS, "The Tue 05 Jan expiry is a weekly one, as tested")]
    monthly = shadow_fit(day_of(2026, 12, 29))[0]
    assert monthly["state"] == UNKNOWN and monthly["text"].startswith("The Tue 29 Dec expiry is the monthly one")
    assert "not reported" in monthly["text"]
    assert expiry_tuesday(day_of(2027, 1, 25)) == day_of(2027, 1, 26)  # Republic Day moves it to the Monday
    assert shadow_fit(day_of(2027, 1, 25))[0]["state"] == UNKNOWN
    assert expiry_tuesday(day_of(2027, 1, 5)) == day_of(2027, 1, 5)
    assert shadow_fit(None) == [mark(UNKNOWN, "The next expiry is not known")]


# ----- the forward test ----------------------------------------------------------------------------------------------
def test_the_forward_test_is_a_running_estimate_beside_the_backtest_and_never_a_tick() -> None:
    assert registered_forward({}, "results_short") == mark(UNKNOWN, "No counted paper trade yet.")
    some = registered_forward({"n": 3, "wins": 2, "mean_bps": 41.0, "se_bps": 30.0}, "results_short")
    assert some["state"] == UNKNOWN
    assert some["text"].startswith("3 counted, 2 won, mean +41 bps ± 30 after costs; so far below the backtest's "
                                   "+68 bps in 2025-26.")
    above = registered_forward({"n": 3, "wins": 3, "mean_bps": 90.0, "se_bps": None}, "results_short")
    assert "so far at or above the backtest's +68 bps" in above["text"] and "±" not in above["text"]
    assert registered_forward({"n": 1, "mean_bps": None}, "gap_fade")["text"] == "1 counted, no result yet."


def test_a_shadow_experiments_forward_test_says_its_trades_and_the_wings_share_of_premium() -> None:
    assert shadow_forward({"pending": True}, "wing_ratio")["text"] == "Rules pending: nothing traded."
    assert shadow_forward({"t60": {"n": 0}}, "wing_ratio")["text"] == "No paper trade yet."
    wing = shadow_forward({"t60": {"n": 2, "wins": 1, "mean_net": 1250.0}}, "wing_ratio")
    assert wing["state"] == UNKNOWN
    assert wing["text"].startswith("2 paper trades at the backtest-equivalent fill, 1 won, mean +Rs 1,250 after costs "
                                   "(+5.0% of the Rs 25,000 premium).")
    condor = shadow_forward({"t60": {"n": 1, "wins": 0, "mean_net": -800.0}}, "eve_condor")
    assert "1 paper trade at" in condor["text"] and "mean −Rs 800 after costs." in condor["text"]


# ----- off the alert path ------------------------------------------------------------------------------------------
def test_the_new_modules_read_no_strategy_and_change_nothing() -> None:
    pkg = Path(confidence.__file__).parent
    assert _imports(pkg / "confidence.py") <= {"options", "shadow", "timeutil"}
    assert _imports(pkg / "howto.py") <= {"shadow"}
