"""The evidence behind each trading idea and its confidence grade (0.23.0; the research's full figures in 0.24.1;
the rule's n/a checks and two failed checks in 0.24.2), for the Trading ideas tab and Telegram.

Display only: nothing here changes a rule, a fingerprint, a count or a paper trade. Every research figure is copied
as the research thread reported it (the rules' own claims, and the figures it read from its research files on 28 Dec
2026); the app has not re-measured any of them. A check without a result is None: it shows as not reported, or as
what the research said instead (not computed), and never counts as passed. A check that cannot apply is NA (the
research's n/a): it is left out, so it neither passes nor blocks High. ``grade`` turns the figures,
the checks and today's setup into High, Medium or Experimental by the fixed rule in ``GRADE_RULE``, which the tab
shows, with each reason as a tick, a cross or a dash: never a percentage. The live forward test is shown beside it as
a running estimate only: no verdict rule is registered for it (docs/signals-forward-test.md), so it does not move the
grade."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .options import monthly_expiry_today
from .shadow import PREMIUM
from .timeutil import day_start_utc

PASS, FAIL, UNKNOWN, NA = "pass", "fail", "unknown", "na"  # NA: a check that cannot apply, left out
HIGH, MEDIUM, EXPERIMENTAL = "High", "Medium", "Experimental"
THIN_TRADES = 100          # fewer trades than this in the untouched period is a thin sample
FAILED_EXPERIMENTAL = 2    # this many failed checks or more make an idea Experimental
TUESDAY = 1                # NIFTY's options expire on Tuesdays (Monday 0)
NOON = 12 * 3600           # a time inside the day, whatever the time zone
T_5PCT = 1.96              # a t-statistic at least this is significant at the usual 5% level
NOT_REPORTED = "not reported"
MARKED_NA = "the research marked it n/a"
PICK, UNTOUCHED = "Rules picked", "Untouched"
CAPTION = "Backtest, the average trade after costs"
SOURCE = ("Figures as the research thread read them from its research files on 28 Dec 2026; the app has not "
          "re-measured them. A figure it has not given shows as not reported.")
GRADE_RULE = (
    "High: positive after costs in both periods (the one the rules were picked on, and a later one kept untouched), "
    f"every check that applies passed, at least {THIN_TRADES} trades in the untouched period, and today's setup inside "
    "what was tested.",
    f"Medium: positive in both periods, but one check failed or has no result, the sample is thin (under "
    f"{THIN_TRADES} trades in the untouched period, or not reported), or today's setup is not yet known to match "
    "what was tested.",
    "Experimental: two or more checks failed, the two periods not both shown positive, today's setup outside what "
    "was tested, or a shadow-bucket idea, which stays Experimental until it passes its own forward test.",
    "A check that cannot apply (n/a in the research), such as another market for a rule on single stocks, is left "
    "out. A check with no result (not reported or not computed) never counts as passed. ✓ passed · ✗ failed · – no "
    "result or not known yet · ○ does not apply. The live forward test is shown as a running estimate: no verdict "
    "rule is registered for it, so it does not change the grade.",
)
CHECKS = (  # (key, short name, what passing means)
    ("deflated", "deflated Sharpe", "still good after allowing for the many versions tried"),
    ("placebo", "placebo dates", "the same rule on random days makes nothing"),
    ("bootstrap", "bootstrap", "resampled trades stay above zero"),
    ("slow_fill", "slower fills", "still positive with later entries and exits"),
    ("other_market", "another market", "works on an index or set of stocks it was not found on"),
    ("t_stat", "significance", f"a t-statistic of at least {T_5PCT}, the usual 5% level"),
)


@dataclass(frozen=True, slots=True)
class Period:
    label: str                      # PICK or UNTOUCHED
    net: float | None = None        # the average net a trade after costs, in the idea's unit
    trades: int | None = None
    win_pct: float | None = None
    span: str = ""                  # the dates it covers


@dataclass(frozen=True, slots=True)
class Research:
    code: str                       # the research thread's own name for the idea: exports and the source line only
    unit: str                       # what ``net`` is in: "bps" of the trade value, or "% of ..."
    periods: tuple[Period, Period]  # when the rules were picked, then a later period kept untouched
    checks: Mapping[str, tuple[bool | str | None, str]] = field(default_factory=dict)  # key: (result, what was said):
    # True passed, False failed, NA cannot apply (left out), None no result
    shadow: bool = False
    notes: tuple[str, ...] = ()     # what else the research said: its version, stability and caveats
    tested: str = ""                # the setups the backtest covered, to set today's against
    monthly: tuple[str, str] | None = None  # a shadow idea on a monthly expiry: (state, what the research said)
    caption: str = CAPTION          # what the table's figures are for


RESEARCH: dict[str, Research] = {
    "results_short": Research(
        "S2_G", "bps", (Period(PICK, 78.0, 211, 63.0, "Feb–Dec 2024"),
                        Period(UNTOUCHED, 69.0, 460, 61.5, "9 Jan 2025 – 16 Nov 2026")),
        {"deflated": (True, "0.94, over 164 versions tried"),
         "placebo": (True, "random shorts the same days of stocks without results: 25 and 15 bps before costs, "
                           "against the rule's 61 and 72; p 0.000"),
         "bootstrap": (True, "block bootstrap: the chance of a mean of zero or less, 0"),
         "slow_fill": (True, "+48 bps with 10 bps a side more slippage"),
         "other_market": (NA, MARKED_NA),
         "t_stat": (True, "t 3.83 by day")},
        notes=("With the weak-open filter, as traded here; without it +42 bps and +56 (the rule's own claim).",
               "On cleaned data +74 bps and +68 bps, the figures in the rule's own claim.",
               "Without its best 5 days: +46 bps a trade in the untouched period.",
               "All 12 quarters since the start of 2024 were positive.",
               "Caveat: the rules were picked on one short year.",
               "Needs an intraday short or the stock future."),
        tested="A gap under 2% either way from the 15:29 price; days NIFTY opened below −0.09% left out; stocks "
               "trading about ₹155 crore a day (a 20-day median), the lowest 5% under about ₹60 crore."),
    "gap_fade": Research(
        "S1b, long only", "bps", (Period(PICK, 52.5, 403, 52.6, "2022–24"),
                                  Period(UNTOUCHED, 61.8, 284, 55.3, "10 Jan 2025 – 16 Dec 2026")),
        {"deflated": (False, "0.66 to 0.70 for the S1b family"),
         "placebo": (False, "random stocks gapping the same way: p 0.11"),
         "bootstrap": (False, "about a 10% chance of a loss, in the two-sided version"),
         "slow_fill": (False, "10 bps a side more slippage leaves about +7 bps two-sided, and half the edge is gone by "
                              "09:16: 34 against 17 bps before costs"),
         "other_market": (NA, MARKED_NA),
         "t_stat": (True, "t 2.1 by day")},
        notes=("A realistic version, wider than the rule traded here: EQ-series stocks from a broad liquid set, not "
               "only F&O stocks, leaving out days a stock opened at its price band or was locked.",
               "The rule's own claim, on stocks: +40 bps and +20 bps.",
               "Without its best 10 days: about 0 in the untouched period.",
               "The long side was split out after the results were seen, so it is a hypothesis.",
               "The short side made about 0 in 2025-26 and is not traded here."),
        tested="Gaps from −8% to −2% from the 15:29 price, on days the median stock's gap was zero or below; stocks "
               "trading about ₹120 crore a day (a 20-day median), the lowest 5% under about ₹54 crore.",
        caption="Backtest of a wider version than the rule traded here (the first note says how), the average trade "
                "after costs"),
    "wing_ratio": Research(
        "SHADOW_WING_RATIO", "% of premium", (Period(PICK, 9.2, 141, 62.4, "17 Mar 2022 – 19 Dec 2024"),
                                              Period(UNTOUCHED, 10.4, 73, 63.0, "2 Jan 2025 – 19 May 2026")),
        {"deflated": (None, "not computed for the nested pick"),
         "placebo": (True, "the side picked at random: p 0.00"),
         "slow_fill": (False, "at the worse price of the next 2 minutes +6.1%, t 1.18 by day, and −1.7k without "
                              "its best 3 days"),
         "other_market": (False, "Sensex +5.7% to +6.2%, under t 1.5 and erased by the worse fill; Bank Nifty too "
                                 "few trades"),
         "t_stat": (False, "t 1.88 by day, 2.35 by trade")},
        shadow=True,
        notes=("The research's nested pick: decisions 12:00-14:50, q95, held 45 minutes.",
               "141 trades on 75 days, then 73 on 37; in 2022-24 t 3.00 by trade and 3.33 by day.",
               "By year: 2022 +1.5%, 2023 +14.1%, 2024 +13.1%, 2025 +2.4% (t 0.5), first half of 2026 +31.7%; "
               "+3.5% before September 2025 and +18.0% since.",
               "With 1% a side more cost +9.4% (t 1.71), with 2% +7.2% (t 1.35).",
               "The research expects +3% to +8% of premium."),
        tested="NIFTY's weekly expiry days, monthly ones included (each is that week's expiry), on the expiry day "
               "only; data to 2 Jul 2026.",
        monthly=(PASS, "the backtest took monthly expiries too, each as that week's expiry")),
    "eve_condor": Research(
        "SHADOW_EVE_CONDOR", "% of max loss", (Period(PICK, 3.37, 146, 53.4, "5 Jan 2022 – 18 Dec 2024"),
                                               Period(UNTOUCHED, 5.55, 66, 54.5, "1 Jan 2025 – 18 May 2026")),
        {"deflated": (False, "deflated PSR 0.47"),
         "placebo": (True, "the same trade on nights 2 to 4 days before an expiry: p 0.0001 and 0.0015"),
         "bootstrap": (True, "the chance of a mean of zero or less: 0.003 and 0.024"),
         "slow_fill": (None, "not separately reported"),
         "other_market": (False, "Sensex failed, also with strikes set as a share of spot (−0.3%)"),
         "t_stat": (False, "t 1.94; 2.69 in 2022-24")},
        shadow=True,
        notes=("The research's version V1_EVE_WN.",
               "The stop was hit on 60% of trades in 2022-24 and 55% in 2025-26.",
               "Since NIFTY's expiries moved to Tuesday: t 0.91.",
               "A check on NSE's daily files for the nights of Jul-Dec 2026: +3.5%, t 4.2."),
        tested="The night before an expiry only, before weekly expiries with 53 monthly ones among them; on the "
               "monthly nights the results were mixed: −0.66% in 2022-24, +12.9% in 2025-26.",
        monthly=(UNKNOWN, "inside what was tested, but the monthly nights were mixed (−0.66% of the maximum loss a "
                          "trade in 2022-24, +12.9% in 2025-26), so how this one does is not known")),
}


def mark(state: str, text: str) -> dict[str, str]:
    return {"state": state, "text": text}


def figure(value: float | None, unit: str) -> str:
    """``+74 bps``, ``+9.2% of premium``; "not reported" for None."""
    if value is None:
        return NOT_REPORTED
    number = f"{'+' if value >= 0 else '−'}{abs(value):g}"
    return f"{number}{unit}" if unit.startswith("%") else f"{number} {unit}"


def periods_mark(r: Research) -> dict[str, str]:
    first, second = (p.net for p in r.periods)
    if first is None or second is None:
        return mark(UNKNOWN, "Positive in both periods: not reported by period")
    said = (f"{figure(first, r.unit)} when the rules were picked, {figure(second, r.unit)} in the untouched period, "
            "after costs")
    if first > 0 and second > 0:
        return mark(PASS, f"Positive in both periods: {said}")
    return mark(FAIL, f"Not positive in both periods: {said}")


def check_states(r: Research) -> list[tuple[str, str]]:
    """Each check's short name and state: PASS, FAIL, NA (cannot apply, left out) or UNKNOWN (no result)."""
    def state(ok: bool | str | None) -> str:
        if ok is True or ok is False:
            return PASS if ok else FAIL
        return NA if ok == NA else UNKNOWN
    return [(short, state(r.checks.get(key, (None, ""))[0])) for key, short, _ in CHECKS]


def checks_mark(r: Research) -> dict[str, str]:
    got = check_states(r)
    applies = [(short, s) for short, s in got if s != NA]
    failed = [short for short, s in applies if s == FAIL]
    open_ = [short for short, s in applies if s == UNKNOWN]
    left_out = [short for short, s in got if s == NA]
    count = f"{len(applies) - len(failed) - len(open_)} of {len(applies)} passed"
    rest = (f"; no result for {', '.join(open_)}" if open_ else "") + (
        f"; {', '.join(left_out)} does not apply" if left_out else "")
    if len(failed) >= FAILED_EXPERIMENTAL:
        return mark(FAIL, f"Checks: {count}; {len(failed)} failed ({', '.join(failed)}), which makes it "
                          f"Experimental{rest}")
    if failed:
        return mark(FAIL, f"Checks: {count}; {failed[0]} failed{rest}")
    if open_:
        return mark(UNKNOWN, f"Checks: {count}{rest}")
    return mark(PASS, f"All {len(applies)} checks that apply passed{rest}" if left_out else
                f"All {len(applies)} checks passed")


def sample_mark(r: Research) -> dict[str, str]:
    n = r.periods[1].trades
    if n is None:
        return mark(UNKNOWN, "Sample: the number of trades in the untouched period was not reported")
    if n < THIN_TRADES:
        return mark(FAIL, f"Thin sample: {n} trades in the untouched period, under {THIN_TRADES}")
    return mark(PASS, f"Sample: {n:,} trades in the untouched period")


def today_mark(fit: Sequence[Mapping[str, str]]) -> dict[str, str]:
    if not fit:
        return mark(UNKNOWN, "Today: no idea yet")
    bad = [m["text"] for m in fit if m["state"] == FAIL]
    if bad:
        return mark(FAIL, f"Today is outside what was tested: {bad[0]}")
    if any(m["state"] == UNKNOWN for m in fit):
        return mark(UNKNOWN, "Today: not every part of the setup is known to match what was tested")
    return mark(PASS, "Today's setup is inside what was tested")


def grade(r: Research, fit: Sequence[Mapping[str, str]]) -> dict[str, Any]:
    """The grade by ``GRADE_RULE``, with its reasons in order: the periods, the checks, the sample and today; and how
    many of the checks that apply passed, and how many cannot apply, for the card."""
    marks = [periods_mark(r), checks_mark(r), sample_mark(r), today_mark(fit)]
    positive, checks, sample, today = (m["state"] for m in marks)
    states = [s for _, s in check_states(r)]
    if r.shadow:
        marks.insert(0, mark(FAIL, "In the shadow bucket: Experimental until it passes its own forward test"))
    if r.shadow or positive != PASS or today == FAIL or states.count(FAIL) >= FAILED_EXPERIMENTAL:
        level = EXPERIMENTAL
    elif checks == PASS and sample == PASS and today == PASS:
        level = HIGH
    else:
        level = MEDIUM
    return {"grade": level, "marks": marks, "passed": states.count(PASS), "checks": len(states) - states.count(NA),
            "na": states.count(NA)}


def evidence(key: str) -> dict[str, Any]:
    """The backtest by period, the robustness checks, what else the research said, what was tested and where the
    figures come from."""
    r = RESEARCH[key]
    return {"code": r.code, "unit": r.unit, "notes": list(r.notes), "tested": r.tested, "source": SOURCE,
            "caption": r.caption,
            "periods": [{"label": p.label, "span": p.span, "net": figure(p.net, r.unit),
                         "trades": NOT_REPORTED if p.trades is None else f"{p.trades:,}",
                         "win": NOT_REPORTED if p.win_pct is None else f"{p.win_pct:g}%"} for p in r.periods],
            "checks": [_check(r, key, short, means) for key, short, means in CHECKS]}


def _check(r: Research, key: str, short: str, means: str) -> dict[str, str]:
    ok, said = r.checks.get(key, (None, ""))
    name = f"{short[0].upper()}{short[1:]}, {means}"
    if ok == NA:  # cannot apply: left out of the grade, neither a pass nor a block
        return mark(NA, f"{name}: does not apply" + (f" ({said})" if said else "") + "; left out of the grade")
    if ok is None:  # no result: what the research said instead (not computed), else not reported
        return mark(UNKNOWN, f"{name}: {said or NOT_REPORTED}")
    return mark(PASS if ok else FAIL, f"{name}: {'passed' if ok else 'failed'}" + (f" ({said})" if said else ""))


def registered_fit(row: Mapping[str, Any], terms: str, min_value_cr: float) -> list[dict[str, str]]:
    """Today's idea against what was tested: inside the rule's numbers (``terms`` says them), the stock's turnover,
    the filing's timing, the night's filings read, the gap's 15:29 base, entered in time, and the registered
    settings."""
    short = row["rule"] == "results_short"
    seen = f"gap {row['gap_pct']:+.1f}%"
    if short and row.get("nifty_pct") is not None:
        seen += f", NIFTY {row['nifty_pct']:+.2f}%"
    elif not short and row.get("market_pct") is not None:
        seen += f", the market {row['market_pct']:+.1f}%"
    dropped = row["state"] == "dropped"
    out = [mark(FAIL if dropped else PASS,
                f"{'No longer inside' if dropped else 'Inside'} the rule as tested: {seen}; it takes {terms}")]
    floor = f"the research took stocks trading ₹{min_value_cr:g} crore or more a day (a 20-day median)"
    value = row.get("value_cr")
    out.append(mark(UNKNOWN, f"Turnover the session before not seen; {floor}") if value is None else
               mark(PASS if value >= min_value_cr else FAIL, f"Traded ₹{value:,.0f} crore the session before; {floor}"))
    if short:
        first = (row.get("filings") or [None])[0]
        out.append(mark(PASS, f"Results filed {first['time']} ({first['source']}): between 15:30 the session before "
                              "and 09:07, as tested") if first else mark(UNKNOWN, "The results filing's time is "
                                                                                  "not known"))
    if row["checked"]:
        out.append(mark(PASS, "The night's NSE filings were all read" if short else
                    "No NSE filing from the company overnight, and the night's NSE filings were all read"))
    else:
        out.append(mark(FAIL, f"Not every check could be made: {row['check_note'] or 'the filings were not read'}"))
    out.append(mark(PASS, "Gap read from the 15:29 price the session before, as tested") if row["base_1529"] else
               mark(FAIL, "Gap read from the official close, not the 15:29 price the research used"))
    out.append(mark(PASS, "Seen by 09:07, in time to enter at the auction price, as tested") if row["early"] else
               mark(FAIL, f"Seen at {row['seen']}, too late for the auction price the research entered at"))
    if row.get("fingerprint") and not row.get("registered"):
        out.append(mark(FAIL, "Made under changed settings, not the registered ones"))
    return out


def expiry_tuesday(day: int) -> int:
    """The Tuesday an expiry belongs to: the expiry itself, or the Tuesday after it when a holiday moved it earlier."""
    return day + (TUESDAY - (day + 3) % 7) % 7  # day 0, 1 Jan 1970, was a Thursday (weekday 3)


def shadow_fit(key: str, expiry_day: int | None) -> list[dict[str, str]]:
    """The next expiry against what was tested: a weekly one is; a monthly one as the research said for this idea (the
    skew buy took them as that week's expiry; the condor's monthly nights were mixed). A monthly expiry a holiday
    moved a day earlier (Tue 26 Jan 2027, Republic Day, to Mon 25 Jan) is still the monthly one."""
    if expiry_day is None:
        return [mark(UNKNOWN, "The next expiry is not known")]
    when = (date(1970, 1, 1) + timedelta(days=expiry_day)).strftime("%a %d %b")
    if monthly_expiry_today(day_start_utc(expiry_tuesday(expiry_day)) + NOON):
        state, said = RESEARCH[key].monthly or (UNKNOWN, "whether the backtest took monthly expiries was not reported")
        return [mark(state, f"The {when} expiry is the monthly one: {said}")]
    return [mark(PASS, f"The {when} expiry is a weekly one, as tested")]


def registered_forward(t: Mapping[str, Any], key: str) -> dict[str, str]:
    """The registered forward test so far, beside the backtest's untouched period: a running estimate."""
    n = int(t.get("n") or 0)
    if not n:
        return mark(UNKNOWN, "No counted paper trade yet.")
    r = RESEARCH[key]
    mean, se, back = t.get("mean_bps"), t.get("se_bps"), r.periods[1].net
    if mean is None:
        return mark(UNKNOWN, f"{n} counted, no result yet.")
    spread = f" ± {se:.0f}" if se is not None else ""
    where = "" if back is None else (f"; so far {'below' if mean < back else 'at or above'} the backtest's "
                                     f"{figure(back, r.unit)} a trade in its untouched period")
    return mark(UNKNOWN, f"{n} counted, {t.get('wins', 0)} won, mean {mean:+.0f} bps{spread} after costs{where}. A "
                         "running estimate: no verdict rule is registered, and a few trades say little.")


def shadow_forward(e: Mapping[str, Any], key: str) -> dict[str, str]:
    """A shadow experiment's own paper trades so far, at the backtest-equivalent fill: a running estimate."""
    if e.get("pending"):
        return mark(UNKNOWN, "Rules pending: nothing traded.")
    t = e.get("t60") or {}
    n = int(t.get("n") or 0)
    if not n:
        return mark(UNKNOWN, "No paper trade yet.")
    mean = t.get("mean_net")
    money = "no result yet" if mean is None else f"{'+' if mean >= 0 else '−'}Rs {abs(mean):,.0f}"
    share = (f" ({mean / PREMIUM * 100:+.1f}% of the Rs {PREMIUM:,.0f} premium)"
             if mean is not None and RESEARCH[key].unit == "% of premium" else "")
    return mark(UNKNOWN, f"{n} paper trade{'' if n == 1 else 's'} at the backtest-equivalent fill, {t.get('wins', 0)} "
                         f"won, mean {money} after costs{share}. A running estimate: no pass rule is registered yet.")
