"""The evidence behind each trading idea and its confidence grade (0.23.0), for the Trading ideas tab and Telegram.

Display only: nothing here changes a rule, a fingerprint, a count or a paper trade. Every research figure is copied
as the research thread reported it (the rules' own claims, and its note of 28 Dec 2026); the app has not re-measured
any of them. A figure or a check the thread has not given the app is None: it shows as "not reported" and never
counts as passed. ``grade`` turns the figures, the checks and today's setup into High, Medium or Experimental by the
fixed rule in ``GRADE_RULE``, which the tab shows, with each reason as a tick, a cross or a dash: never a percentage.
The live forward test is shown beside it as a running estimate only: no verdict rule is registered for it
(docs/signals-forward-test.md), so it does not move the grade."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .options import monthly_expiry_today
from .shadow import PREMIUM
from .timeutil import day_start_utc

PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"
HIGH, MEDIUM, EXPERIMENTAL = "High", "Medium", "Experimental"
THIN_TRADES = 100          # fewer trades than this in the untouched period is a thin sample
TUESDAY = 1                # NIFTY's options expire on Tuesdays (Monday 0)
NOON = 12 * 3600           # a time inside the day, whatever the time zone
T_5PCT = 1.96              # a t-statistic at least this is significant at the usual 5% level
NOT_REPORTED = "not reported"
PICK, UNTOUCHED = "2022-24 (rules picked)", "2025-26 (untouched)"
SOURCE = ("Figures as the research thread reported them; the app has not re-measured them. Anything it has not "
          "reported shows as not reported.")
GRADE_RULE = (
    "High: positive after costs in both periods (2022-24, when the rules were picked, and 2025-26, untouched), "
    "every check passed, and today's setup inside what was tested.",
    f"Medium: positive in both periods, but a check failed or was not reported, or the sample is thin (under "
    f"{THIN_TRADES} trades in 2025-26, or not reported).",
    "Experimental: a shadow-bucket idea, today's setup outside what was tested, or the two periods not both shown "
    "positive. A shadow idea never shows above Medium until it passes its own forward test.",
    "Not reported never counts as passed. ✓ passed · ✗ failed · – not reported or not known yet. The live forward "
    "test is shown as a running estimate: no verdict rule is registered for it, so it does not change the grade.",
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
    label: str
    net: float | None = None        # the average net a trade after costs, in the idea's unit
    trades: int | None = None
    win_pct: float | None = None


@dataclass(frozen=True, slots=True)
class Research:
    code: str                       # the research thread's own name for the idea: exports and the source line only
    unit: str                       # what ``net`` is in: "bps" of the trade value, or "% of ..."
    periods: tuple[Period, Period]  # 2022-24, when the rules were picked, then 2025-26, untouched
    checks: Mapping[str, tuple[bool | None, str]] = field(default_factory=dict)  # key: (passed, what was said)
    shadow: bool = False
    note: str = ""


RESEARCH: dict[str, Research] = {
    "results_short": Research(
        "S2_G", "bps", (Period(PICK, 74.0), Period(UNTOUCHED, 68.0, 455)),
        note="With the weak-open filter, as traded here; without it +42 bps and +56. Needs an intraday short or "
             "the stock future."),
    "gap_fade": Research(
        "S1b, long only", "bps", (Period(PICK, 40.0), Period(UNTOUCHED, 20.0)),
        note="On stocks. The short side made about 0 in 2025-26, and ETFs' stale opening prices had made 36% of "
             "the earlier result: neither is traded here."),
    "wing_ratio": Research(
        "SHADOW_WING_RATIO", "% of premium", (Period(PICK, 9.2), Period(UNTOUCHED, 10.4)),
        {"t_stat": (False, "t 1.88"),
         "slow_fill": (None, "the research expects +3% to +8% of premium once fills are slower")},
        shadow=True, note="The thread's note gave +9.2% and +10.4% of premium in its 2022-24, 2025-26 order, with "
                          "t 1.88."),
    "eve_condor": Research(
        "SHADOW_EVE_CONDOR", "% of max loss", (Period(PICK), Period(UNTOUCHED)),
        {"t_stat": (False, "t 1.94"), "other_market": (False, "failed on Sensex")},
        shadow=True, note="+5.55% of the maximum loss a trade (t 1.94), not split by period."),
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
    said = f"{figure(first, r.unit)} in 2022-24 and {figure(second, r.unit)} in 2025-26, after costs"
    if first > 0 and second > 0:
        return mark(PASS, f"Positive in both periods: {said}")
    return mark(FAIL, f"Not positive in both periods: {said}")


def checks_mark(r: Research) -> dict[str, str]:
    got = [(short, r.checks.get(key, (None, ""))[0]) for key, short, _ in CHECKS]
    failed = [short for short, ok in got if ok is False]
    unknown = sum(1 for _, ok in got if ok is None)
    passed = len(got) - unknown - len(failed)
    if failed:
        rest = f"; {unknown} not reported" if unknown else ""
        return mark(FAIL, f"Checks: {', '.join(failed)} failed{rest}")
    if unknown:
        return mark(UNKNOWN, f"Checks: {unknown} of {len(got)} not reported" + (f", {passed} passed" if passed else ""))
    return mark(PASS, f"All {len(got)} checks passed")


def sample_mark(r: Research) -> dict[str, str]:
    n = r.periods[1].trades
    if n is None:
        return mark(UNKNOWN, "Sample: the number of 2025-26 trades was not reported")
    if n < THIN_TRADES:
        return mark(FAIL, f"Thin sample: {n} trades in 2025-26, under {THIN_TRADES}")
    return mark(PASS, f"Sample: {n:,} trades in 2025-26")


def today_mark(fit: Sequence[Mapping[str, str]]) -> dict[str, str]:
    if not fit:
        return mark(UNKNOWN, "Today: no idea yet")
    bad = [m["text"] for m in fit if m["state"] == FAIL]
    if bad:
        return mark(FAIL, f"Today is outside what was tested: {bad[0]}")
    if any(m["state"] == UNKNOWN for m in fit):
        return mark(UNKNOWN, "Today: not every part of the setup could be set against what was tested")
    return mark(PASS, "Today's setup is inside what was tested")


def grade(r: Research, fit: Sequence[Mapping[str, str]]) -> dict[str, Any]:
    """The grade by ``GRADE_RULE``, with its reasons in order: the periods, the checks, the sample and today."""
    marks = [periods_mark(r), checks_mark(r), sample_mark(r), today_mark(fit)]
    positive, checks, sample, today = (m["state"] for m in marks)
    if r.shadow:
        marks.insert(0, mark(FAIL, "In the shadow bucket: Experimental until it passes its own forward test"))
    if r.shadow or positive != PASS or today == FAIL:
        level = EXPERIMENTAL
    elif checks == PASS and sample == PASS and today == PASS:
        level = HIGH
    else:
        level = MEDIUM
    return {"grade": level, "marks": marks}


def evidence(key: str) -> dict[str, Any]:
    """The backtest by period, the robustness checks, what else the thread said and where the figures come from."""
    r = RESEARCH[key]
    return {"code": r.code, "unit": r.unit, "note": r.note, "source": SOURCE,
            "periods": [{"label": p.label, "net": figure(p.net, r.unit),
                         "trades": NOT_REPORTED if p.trades is None else f"{p.trades:,}",
                         "win": NOT_REPORTED if p.win_pct is None else f"{p.win_pct:g}%"} for p in r.periods],
            "checks": [_check(r, key, short, means) for key, short, means in CHECKS]}


def _check(r: Research, key: str, short: str, means: str) -> dict[str, str]:
    ok, said = r.checks.get(key, (None, ""))
    word = NOT_REPORTED if ok is None else "passed" if ok else "failed"
    detail = f" ({said})" if said else ""
    return mark(UNKNOWN if ok is None else PASS if ok else FAIL,
                f"{short[0].upper()}{short[1:]}, {means}: {word}{detail}")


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


def shadow_fit(expiry_day: int | None) -> list[dict[str, str]]:
    """The next expiry against what was tested: a weekly one is; whether a monthly one was is not reported. A monthly
    expiry a holiday moved a day earlier (Tue 26 Jan 2027, Republic Day, to Mon 25 Jan) is still the monthly one."""
    if expiry_day is None:
        return [mark(UNKNOWN, "The next expiry is not known")]
    when = (date(1970, 1, 1) + timedelta(days=expiry_day)).strftime("%a %d %b")
    if monthly_expiry_today(day_start_utc(expiry_tuesday(expiry_day)) + NOON):
        return [mark(UNKNOWN, f"The {when} expiry is the monthly one: whether the backtest took monthly expiries "
                              "was not reported")]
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
                                     f"{figure(back, r.unit)} in 2025-26")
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
