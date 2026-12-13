"""The forward test, fixed in advance: what counts, when it is judged, and what ends it.

Registered on 13 December 2026, before any live grade-A trade was recorded (the full protocol,
with the reasoning behind each number, is ``docs/forward-test-protocol.md``). Changing these
numbers after seeing live results would turn the test into a search, so they are constants.

* Unit: one grade-A plan alert (the card's entry zone touched for the first time).
* Primary result: the R of the trade you would have had, after real costs. With options (the
  default), that is the ``option_outcome`` row: bought at the ask moments after the alert, sold at
  the bid when the stock hit its stop or target or timed out, less charges, over the option risk
  the card showed. With futures or cash it is the stock's R less the cost model in ``obscan.costs``.
* Looks: after 75, 150, 225 and 300 trades, in time order, and never in between.
* Stop for futility when the upper bound is below zero: mean + 2.33 x SE at the first three
  looks, mean + 1.96 x SE at the last. Stop for success only when the lower bound is above zero:
  mean - 3.29 x SE at the first three looks (a deliberately high bar), mean - 1.96 x SE at the last.
  Standard errors are clustered by trading day.
* At 300 trades with neither: inconclusive, which for a strategy this marginal means "not proven".
* Only real trades count: rows from practice feeds (simulated prices or practice option quotes)
  and rows from before the registration date are left out.
* With options, a trade whose option had no usable quote at the alert or the exit has no result
  and is left out. The status says how many: if quotes go missing mostly in fast markets, the
  options test leans toward calm ones.

Amendment 1, also 13 December 2026, before any forward trade (third-pass audit):

* Standard errors are clustered two ways, by trading day and by stock (``evaluate.two_way_se``),
  so one stock's run of luck cannot carry the verdict.
* Options: when more than ``MAX_MISSING_QUOTES`` (25%) of the grade-A trades up to a look have no
  option result, that look cannot stop for success, and the last look is inconclusive whatever
  the mean. Futility can still stop the test: stopping a loser is never the costly mistake.
* Options: the status also gives the stock result of every grade-A trade (intent to treat) and of
  the trades without a quote, so a gap between priced and unpriced trades shows.
* Futures are judged on the stock's price path (the future is assumed to move with the stock for
  the minutes a trade lasts) and pay a tick a fill on top of the cost model.
* The plan's exit is the fixed 2R target the backtest measured (``journal.PlanTracker``).
* Descriptive only, never a decision: results by alert time (13:00-14:00, 14:00-15:00, 15:00-15:30)
  and, for options, by implied volatility at entry, so live results can be read against the
  replay's volatility grid, which was an assumption, not a measurement.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from .costs import slippage_bps
from .evaluate import clustered_se, two_way_se
from .timeutil import ist_day, ist_seconds_of_day

REGISTERED = "2026-12-13"
AMENDED = "2026-12-13"  # amendment 1, before any forward trade
REGISTERED_DAY = (date.fromisoformat(REGISTERED) - date(1970, 1, 1)).days  # IST day number
LOOKS = (75, 150, 225, 300)
FUTILITY_Z = (2.33, 2.33, 2.33, 1.96)
SUCCESS_Z = (3.29, 3.29, 3.29, 1.96)
MAX_MISSING_QUOTES = 0.25
TIME_BUCKETS = (("13:00-14:00", 13 * 60, 14 * 60), ("14:00-15:00", 14 * 60, 15 * 60), ("15:00-15:30", 15 * 60, 24 * 60))
IV_BUCKETS = (("below 15%", 0.0, 15.0), ("15-20%", 15.0, 20.0), ("20-25%", 20.0, 25.0), ("25-30%", 25.0, 30.0),
              ("30% and up", 30.0, 1e9))


@dataclass(frozen=True)
class Status:
    n: int
    mean: float | None
    se: float | None
    look: int | None          # the last look reached (number of trades), if any
    next_look: int | None
    decision: str             # continue | futility | success | inconclusive
    text: str
    coverage: tuple[int, int] | None = None  # options: (trades with an option result, grade-A trades)
    itt: dict[str, Any] | None = None        # options: the stock result of every grade-A trade
    subgroups: dict[str, Any] | None = None  # descriptive only: by alert time and, for options, by IV

    def as_dict(self) -> dict[str, Any]:
        coverage = None if self.coverage is None else {"priced": self.coverage[0], "trades": self.coverage[1]}
        return {"n": self.n, "mean": self.mean, "se": self.se, "look": self.look, "next_look": self.next_look,
                "decision": self.decision, "text": self.text, "registered": REGISTERED, "amended": AMENDED,
                "looks": list(LOOKS), "coverage": coverage, "max_missing": MAX_MISSING_QUOTES, "itt": self.itt,
                "subgroups": self.subgroups}


def judge(values: list[float], days: list[int], stocks: list[str] | None = None,
          missing: dict[int, float] | None = None) -> Status:
    """Apply the protocol to results in time order (one value, trading day and stock per trade).

    ``missing`` (options): the share of grade-A trades without an option result up to each look."""
    n = len(values)
    reached = [i for i, look in enumerate(LOOKS) if n >= look]
    next_look = next((look for look in LOOKS if n < look), None)
    mean = sum(values) / n if n else None
    se = _se(values, days, stocks) if n >= 2 else None
    if not reached:
        text = (f"Forward test (registered {REGISTERED}): {n} of {LOOKS[0]} grade-A trades before the first look."
                if n else f"Forward test (registered {REGISTERED}): no grade-A trade recorded yet.")
        return Status(n, _r(mean), _r(se), None, next_look, "continue", text)
    for i in reached:
        look = LOOKS[i]
        m = sum(values[:look]) / look
        s = _se(values[:look], days[:look], None if stocks is None else stocks[:look])
        gap = (missing or {}).get(look, 0.0)
        if m + FUTILITY_Z[i] * s < 0:
            return Status(n, _r(m), _r(s), look, None, "futility",
                          f"Stopped at {look} trades: {m:+.3f}R ± {s:.3f}, upper bound below zero. "
                          "Not worth trading with these costs.")
        if m - SUCCESS_Z[i] * s > 0 and gap <= MAX_MISSING_QUOTES:
            return Status(n, _r(m), _r(s), look, None, "success",
                          f"Stopped at {look} trades: {m:+.3f}R ± {s:.3f}, lower bound above zero.")
    last = LOOKS[reached[-1]]
    gap = (missing or {}).get(last, 0.0)
    if last == LOOKS[-1]:
        if gap > MAX_MISSING_QUOTES:
            return Status(n, _r(mean), _r(se), last, None, "inconclusive",
                          f"Ended at {last} trades: {gap:.0%} of grade-A trades had no option quote, more than the "
                          f"{MAX_MISSING_QUOTES:.0%} the protocol allows, so the result is inconclusive whatever "
                          "the mean.")
        return Status(n, _r(mean), _r(se), last, None, "inconclusive",
                      f"Ended at {last} trades without a decision: the edge, if any, is too small to rely on.")
    held = (f" ({gap:.0%} of grade-A trades had no option quote: above {MAX_MISSING_QUOTES:.0%}, no look can stop "
            "for success)") if gap > MAX_MISSING_QUOTES else ""
    return Status(n, _r(mean), _r(se), last, next_look, "continue",
                  f"Look at {last} trades passed with no decision; next look at {next_look}.{held}")


def _se(values: list[float], days: list[int], stocks: list[str] | None) -> float:
    return clustered_se(values, days) if stocks is None else two_way_se(values, days, stocks)


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 4)


def counts(row: dict[str, Any]) -> bool:
    """A journal row the forward test counts: a finished, real grade-A trade since registration."""
    return (row.get("grade") == "A" and row.get("r") is not None and not row.get("practice")
            and ist_day(int(row["alert_ts"])) >= REGISTERED_DAY)


def forward_status(option_rows: list[dict[str, Any]], outcomes: list[dict[str, Any]], instrument: str,
                   cost_bps: float = 0.0) -> Status:
    """The protocol's verdict on the journal so far, for the instrument the user trades."""
    stock = sorted((r for r in outcomes if counts(r)), key=lambda r: r["alert_ts"])
    if instrument == "options":
        rows = sorted((r for r in option_rows if counts(r)), key=lambda r: r["alert_ts"])
        values = [float(r["r"]) for r in rows]
        status = judge(values, [ist_day(r["alert_ts"]) for r in rows], [str(r.get("symbol", "")) for r in rows],
                       _missing_by_look(rows, stock))
        status = replace(status, subgroups={"time": _by_time(rows, values), "iv": _by_iv(rows, values)})
        return _with_coverage(status, rows, stock)
    values = [float(r["r"]) - (cost_bps + slippage_bps(instrument, float(r["entry"]))) / 1e4 * r["entry"]
              / abs(r["entry"] - r["stop"]) for r in stock]
    status = judge(values, [ist_day(r["alert_ts"]) for r in stock], [str(r.get("symbol", "")) for r in stock])
    return replace(status, subgroups={"time": _by_time(stock, values)})


def _missing_by_look(priced: list[dict[str, Any]], stock: list[dict[str, Any]]) -> dict[int, float]:
    """For each look reached: the share of grade-A trades, up to the look's last priced trade, with no option result."""
    out = {}
    for look in LOOKS:
        if len(priced) < look:
            break
        until = priced[look - 1]["alert_ts"]
        trades = max(sum(1 for r in stock if r["alert_ts"] <= until), look)
        out[look] = (trades - look) / trades
    return out


def _by_time(rows: list[dict[str, Any]], values: list[float]) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[float]] = {}
    for row, value in zip(rows, values, strict=True):
        minute = ist_seconds_of_day(int(row["alert_ts"])) // 60
        label = next((name for name, lo, hi in TIME_BUCKETS if lo <= minute < hi), "before 13:00")
        groups.setdefault(label, []).append(value)
    return _described(groups)


def _by_iv(rows: list[dict[str, Any]], values: list[float]) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[float]] = {}
    for row, value in zip(rows, values, strict=True):
        if row.get("iv") is None:
            continue
        iv = float(row["iv"])
        label = next(name for name, lo, hi in IV_BUCKETS if lo <= iv < hi)
        groups.setdefault(label, []).append(value)
    return _described(groups)


def _described(groups: dict[str, list[float]]) -> dict[str, dict[str, Any]]:
    return {label: {"n": len(vals), "mean": round(sum(vals) / len(vals), 4)} for label, vals in groups.items()}


def _with_coverage(status: Status, priced: list[dict[str, Any]], stock: list[dict[str, Any]]) -> Status:
    """Options only: how many finished grade-A trades had an option result to judge, and the stock
    result of every one of them (intent to treat) beside the per-protocol option result."""
    trades = max(len(stock), len(priced))
    missing = trades - len(priced)
    text = status.text
    if missing:
        text = f"{text} {missing} of {trades} grade-A trades had no option quote and are left out."
    itt = None
    if stock:
        keys = {(r.get("symbol"), r["alert_ts"]) for r in priced}
        gone = [float(r["r"]) for r in stock if (r.get("symbol"), r["alert_ts"]) not in keys]
        rs = [float(r["r"]) for r in stock]
        mean = sum(rs) / len(rs)
        se = two_way_se(rs, [ist_day(r["alert_ts"]) for r in stock], [str(r.get("symbol", "")) for r in stock])
        itt = {"n": len(rs), "mean": _r(mean), "se": _r(se), "missing": len(gone),
               "missing_mean": _r(sum(gone) / len(gone)) if gone else None}
        text += f" Stock R of all {len(rs)} grade-A trades (intent to treat, before costs): {mean:+.3f}R"
        text += f"; of the {len(gone)} without a quote: {sum(gone) / len(gone):+.3f}R." if gone else "."
    return replace(status, coverage=(len(priced), trades), text=text, itt=itt)
