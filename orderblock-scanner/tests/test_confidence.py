"""The trading ideas' evidence and confidence grade (0.23.0; the research's full figures 0.24.1; the approved rule
0.24.2): the figures exactly as the research thread reported them, a check without a result never counted as passed,
a check that cannot apply left out, two or more failed checks Experimental, the grade by its fixed rule, today's fit,
and the forward test shown as a running estimate that never moves the grade."""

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
    FAILED_EXPERIMENTAL,
    GRADE_RULE,
    HIGH,
    MARKED_NA,
    MEDIUM,
    NA,
    NOT_REPORTED,
    PASS,
    PICK,
    RESEARCH,
    THIN_TRADES,
    UNKNOWN,
    UNTOUCHED,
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
    def table(key: str) -> list[tuple]:
        return [(p.label, p.span, p.net, p.trades, p.win_pct) for p in RESEARCH[key].periods]

    assert table("results_short") == [(PICK, "Feb–Dec 2024", 78.0, 211, 63.0),
                                      (UNTOUCHED, "9 Jan 2025 – 16 Nov 2026", 69.0, 460, 61.5)]
    assert table("gap_fade") == [(PICK, "2022–24", 52.5, 403, 52.6),
                                 (UNTOUCHED, "10 Jan 2025 – 16 Dec 2026", 61.8, 284, 55.3)]
    assert table("wing_ratio") == [(PICK, "17 Mar 2022 – 19 Dec 2024", 9.2, 141, 62.4),
                                   (UNTOUCHED, "2 Jan 2025 – 19 May 2026", 10.4, 73, 63.0)]
    assert table("eve_condor") == [(PICK, "5 Jan 2022 – 18 Dec 2024", 3.37, 146, 53.4),
                                   (UNTOUCHED, "1 Jan 2025 – 18 May 2026", 5.55, 66, 54.5)]
    assert {k: {c: v[0] for c, v in r.checks.items()} for k, r in RESEARCH.items()} == {
        "results_short": {"deflated": True, "placebo": True, "bootstrap": True, "slow_fill": True,
                          "other_market": NA, "t_stat": True},
        "gap_fade": {"deflated": False, "placebo": False, "bootstrap": False, "slow_fill": False,
                     "other_market": NA, "t_stat": True},
        "wing_ratio": {"deflated": None, "placebo": True, "slow_fill": False, "other_market": False, "t_stat": False},
        "eve_condor": {"deflated": False, "placebo": True, "bootstrap": True, "slow_fill": None, "other_market": False,
                       "t_stat": False}}
    assert "+74 bps and +68 bps" in " ".join(RESEARCH["results_short"].notes)  # the cleaned data: the rule's claim
    assert "not only F&O stocks" in RESEARCH["gap_fade"].notes[0]  # a wider version than the rule traded here
    assert "+40 bps and +20 bps" in " ".join(RESEARCH["gap_fade"].notes)  # the rule's own claim, kept beside it
    assert "about 0" in " ".join(RESEARCH["gap_fade"].notes)  # without its best 10 days
    assert [k for k, r in RESEARCH.items() if r.shadow] == ["wing_ratio", "eve_condor"]
    assert [r.code for r in RESEARCH.values()] == ["S2_G", "S1b, long only", "SHADOW_WING_RATIO",
                                                   "SHADOW_EVE_CONDOR"]
    assert all(r.tested for r in RESEARCH.values())
    assert [k for k, r in RESEARCH.items() if r.monthly] == ["wing_ratio", "eve_condor"]


# ----- the grade -----------------------------------------------------------------------------------------------------
def test_high_needs_both_periods_every_check_the_sample_and_today_and_anything_less_is_medium_or_experimental() -> None:
    assert grade(proven(), INSIDE)["grade"] == HIGH
    one_unreported = proven(checks={**proven().checks, "placebo": (None, "")})
    assert grade(one_unreported, INSIDE)["grade"] == MEDIUM  # not reported never counts as passed
    one_failed = proven(checks={**proven().checks, "bootstrap": (False, "")})
    assert grade(one_failed, INSIDE)["grade"] == MEDIUM
    assert FAILED_EXPERIMENTAL == 2
    two_failed = proven(checks={**one_failed.checks, "placebo": (False, "")})
    assert grade(two_failed, INSIDE)["grade"] == EXPERIMENTAL  # two or more failed checks
    cannot_apply = proven(checks={**proven().checks, "other_market": (NA, MARKED_NA)})
    got = grade(cannot_apply, INSIDE)
    assert got["grade"] == HIGH and (got["passed"], got["checks"], got["na"]) == (5, 5, 1)  # left out, not a block
    assert got["marks"][1] == mark(PASS, "All 5 checks that apply passed; another market does not apply")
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
            nets, itertools.product((True, False, None, NA), repeat=len(CHECK_KEYS)), (455, 20, None),
            (PASS, FAIL, UNKNOWN)):
        r = Research("T", "bps", (Period("a", nets[pnet][0]), Period("b", nets[pnet][1], trades)),
                     dict(zip(CHECK_KEYS, ((c, "") for c in checks), strict=True)), shadow=shadow)
        got = grade(r, [mark(today, "today")])
        both = pnet == "positive"
        if shadow or not both or today == FAIL or sum(c is False for c in checks) >= 2:
            want = EXPERIMENTAL
        elif all(c is True or c == NA for c in checks) and trades is not None and trades >= THIN_TRADES \
                and today == PASS:
            want = HIGH
        else:
            want = MEDIUM
        assert got["grade"] == want, (pnet, checks, trades, today, shadow)
        assert [m["state"] for m in got["marks"]].count(FAIL) >= (1 if shadow else 0)
        assert (got["passed"], got["checks"], got["na"]) == (checks.count(True), len(checks) - checks.count(NA),
                                                             checks.count(NA))


def test_a_shadow_idea_never_shows_above_experimental_even_with_perfect_figures() -> None:
    got = grade(proven(shadow=True), INSIDE)
    assert got["grade"] == EXPERIMENTAL
    assert got["marks"][0] == mark(FAIL, "In the shadow bucket: Experimental until it passes its own forward test")


def test_by_the_approved_rule_the_results_short_is_high_on_a_clean_day_and_every_other_idea_experimental() -> None:
    perfect_day = [mark(PASS, "inside")]
    assert {k: grade(r, perfect_day)["grade"] for k, r in RESEARCH.items()} == {
        "results_short": HIGH, "gap_fade": EXPERIMENTAL, "wing_ratio": EXPERIMENTAL, "eve_condor": EXPERIMENTAL}
    assert grade(RESEARCH["results_short"], [])["grade"] == MEDIUM  # no idea yet: today is not known to match
    assert grade(RESEARCH["results_short"], [mark(FAIL, "gap too big")])["grade"] == EXPERIMENTAL
    short = grade(RESEARCH["results_short"], perfect_day)
    assert [m["state"] for m in short["marks"]] == [PASS, PASS, PASS, PASS]
    assert short["marks"][0]["text"] == ("Positive in both periods: +78 bps when the rules were picked, +69 bps in "
                                         "the untouched period, after costs")
    assert short["marks"][1]["text"] == "All 5 checks that apply passed; another market does not apply"
    assert short["marks"][2]["text"] == "Sample: 460 trades in the untouched period"
    assert (short["passed"], short["checks"], short["na"]) == (5, 5, 1)
    gap = grade(RESEARCH["gap_fade"], perfect_day)
    assert (gap["passed"], gap["checks"], gap["na"]) == (1, 5, 1)
    assert gap["marks"][1] == mark(FAIL, "Checks: 1 of 5 passed; 4 failed (deflated Sharpe, placebo dates, bootstrap, "
                                         "slower fills), which makes it Experimental; another market does not apply")
    condor = grade(RESEARCH["eve_condor"], perfect_day)["marks"]
    assert condor[1]["text"].startswith("Positive in both periods: +3.37% of max loss when the rules were picked")
    assert condor[2] == mark(FAIL, "Checks: 2 of 6 passed; 3 failed (deflated Sharpe, another market, significance), "
                                   "which makes it Experimental; no result for slower fills")
    assert condor[3] == mark(FAIL, f"Thin sample: 66 trades in the untouched period, under {THIN_TRADES}")
    wing = grade(RESEARCH["wing_ratio"], perfect_day)
    assert (wing["passed"], wing["checks"], wing["na"]) == (1, 6, 0)
    assert grade(proven(), INSIDE)["marks"][1] == mark(PASS, "All 6 checks passed")
    one = proven(checks={**proven().checks, "slow_fill": (False, "")})
    assert grade(one, INSIDE)["marks"][1] == mark(FAIL, "Checks: 5 of 6 passed; slower fills failed")


def test_the_grade_rule_shown_in_the_app_says_how_each_grade_is_reached() -> None:
    text = " ".join(GRADE_RULE)
    for words in ("High: positive after costs in both periods", "every check that applies passed",
                  f"at least {THIN_TRADES} trades in the untouched period", "Medium:", "one check failed",
                  "today's setup is not yet known to match", "Experimental: two or more checks failed",
                  "a shadow-bucket idea, which stays Experimental until it passes its own forward test",
                  "A check that cannot apply (n/a in the research), such as another market for a rule on single "
                  "stocks, is left out", "A check with no result (not reported or not computed) never counts as passed",
                  "○ does not apply", f"under {THIN_TRADES} trades in the untouched period",
                  "does not change the grade"):
        assert words in text
    assert "%" not in text.replace("5% level", "")  # reasons as ticks and crosses, never a made-up percentage


# ----- the evidence panel ------------------------------------------------------------------------------------------
def test_the_evidence_lists_both_periods_with_dates_all_six_checks_the_notes_and_what_was_tested(
        monkeypatch: pytest.MonkeyPatch) -> None:
    ev = evidence("results_short")
    assert ev["code"] == "S2_G" and "not re-measured" in ev["source"]
    assert ev["periods"] == [
        {"label": "Rules picked", "span": "Feb–Dec 2024", "net": "+78 bps", "trades": "211", "win": "63%"},
        {"label": "Untouched", "span": "9 Jan 2025 – 16 Nov 2026", "net": "+69 bps", "trades": "460",
         "win": "61.5%"}]
    assert [c["state"] for c in ev["checks"]] == [PASS, PASS, PASS, PASS, NA, PASS]
    assert ev["checks"][0]["text"] == ("Deflated Sharpe, still good after allowing for the many versions tried: "
                                       "passed (0.94, over 164 versions tried)")
    assert ev["checks"][4]["text"] == ("Another market, works on an index or set of stocks it was not found on: "
                                       "does not apply (the research marked it n/a); left out of the grade")
    assert ev["notes"][0].startswith("With the weak-open filter") and ev["tested"].startswith("A gap under 2%")
    wing = evidence("wing_ratio")
    assert [c["state"] for c in wing["checks"]] == [UNKNOWN, PASS, UNKNOWN, FAIL, FAIL, FAIL]
    assert wing["checks"][0]["text"].endswith(": not computed for the nested pick")
    assert wing["checks"][2]["text"].endswith(": not reported")  # the bootstrap: the research said nothing
    assert wing["checks"][-1]["text"].endswith(": failed (t 1.88 by day, 2.35 by trade)")
    assert wing["periods"][1]["net"] == "+10.4% of premium" and wing["caption"] == confidence.CAPTION
    assert evidence("gap_fade")["caption"].startswith("Backtest of a wider version than the rule traded here")
    condor = evidence("eve_condor")
    assert condor["periods"][0]["net"] == "+3.37% of max loss" and condor["periods"][1]["trades"] == "66"
    assert condor["checks"][3]["text"].endswith(": not separately reported")
    monkeypatch.setitem(RESEARCH, "bare", Research("T", "bps", (Period("a"), Period("b"))))
    bare = evidence("bare")
    assert [(p["trades"], p["win"], p["span"]) for p in bare["periods"]] == [(NOT_REPORTED, NOT_REPORTED, "")] * 2
    assert bare["notes"] == [] and bare["tested"] == ""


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


def test_a_weekly_expiry_is_as_tested_and_a_monthly_one_reads_as_the_research_said_for_each_idea() -> None:
    assert shadow_fit("wing_ratio", day_of(2027, 1, 5)) == [
        mark(PASS, "The Tue 05 Jan expiry is a weekly one, as tested")]
    assert shadow_fit("wing_ratio", day_of(2026, 12, 29)) == [
        mark(PASS, "The Tue 29 Dec expiry is the monthly one: the backtest took monthly expiries too, each as that "
                   "week's expiry")]
    condor = shadow_fit("eve_condor", day_of(2026, 12, 29))[0]  # tonight's entry: inside, on the mixed monthly nights
    assert condor["state"] == UNKNOWN and "inside what was tested, but the monthly nights were mixed" in condor["text"]
    assert "−0.66%" in condor["text"] and "+12.9%" in condor["text"]
    assert expiry_tuesday(day_of(2027, 1, 25)) == day_of(2027, 1, 26)  # Republic Day moves it to the Monday
    assert shadow_fit("eve_condor", day_of(2027, 1, 25))[0]["state"] == UNKNOWN
    assert shadow_fit("wing_ratio", day_of(2027, 1, 25))[0]["state"] == PASS
    assert expiry_tuesday(day_of(2027, 1, 5)) == day_of(2027, 1, 5)
    assert shadow_fit("eve_condor", None) == [mark(UNKNOWN, "The next expiry is not known")]


def test_a_monthly_expiry_the_research_said_nothing_about_is_a_dash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(RESEARCH, "unsaid", replace(RESEARCH["wing_ratio"], monthly=None))
    got = shadow_fit("unsaid", day_of(2026, 12, 29))[0]
    assert got == mark(UNKNOWN, "The Tue 29 Dec expiry is the monthly one: whether the backtest took monthly "
                                "expiries was not reported")


# ----- the forward test ----------------------------------------------------------------------------------------------
def test_the_forward_test_is_a_running_estimate_beside_the_backtest_and_never_a_tick() -> None:
    assert registered_forward({}, "results_short") == mark(UNKNOWN, "No counted paper trade yet.")
    some = registered_forward({"n": 3, "wins": 2, "mean_bps": 41.0, "se_bps": 30.0}, "results_short")
    assert some["state"] == UNKNOWN
    assert some["text"].startswith("3 counted, 2 won, mean +41 bps ± 30 after costs; so far below the backtest's "
                                   "+69 bps a trade in its untouched period.")
    above = registered_forward({"n": 3, "wins": 3, "mean_bps": 90.0, "se_bps": None}, "results_short")
    assert "so far at or above the backtest's +69 bps" in above["text"] and "±" not in above["text"]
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
