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
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from .evaluate import clustered_se
from .timeutil import ist_day

REGISTERED = "2026-12-13"
REGISTERED_DAY = (date.fromisoformat(REGISTERED) - date(1970, 1, 1)).days  # IST day number
LOOKS = (75, 150, 225, 300)
FUTILITY_Z = (2.33, 2.33, 2.33, 1.96)
SUCCESS_Z = (3.29, 3.29, 3.29, 1.96)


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

    def as_dict(self) -> dict[str, Any]:
        coverage = None if self.coverage is None else {"priced": self.coverage[0], "trades": self.coverage[1]}
        return {"n": self.n, "mean": self.mean, "se": self.se, "look": self.look, "next_look": self.next_look,
                "decision": self.decision, "text": self.text, "registered": REGISTERED, "looks": list(LOOKS),
                "coverage": coverage}


def judge(values: list[float], days: list[int]) -> Status:
    """Apply the protocol to results in time order (one value and trading day per trade)."""
    n = len(values)
    reached = [i for i, look in enumerate(LOOKS) if n >= look]
    next_look = next((look for look in LOOKS if n < look), None)
    mean = sum(values) / n if n else None
    se = clustered_se(values, days) if n >= 2 else None
    if not reached:
        text = (f"Forward test (registered {REGISTERED}): {n} of {LOOKS[0]} grade-A trades before the first look."
                if n else f"Forward test (registered {REGISTERED}): no grade-A trade recorded yet.")
        return Status(n, _r(mean), _r(se), None, next_look, "continue", text)
    for i in reached:
        look = LOOKS[i]
        sample, sample_days = values[:look], days[:look]
        m = sum(sample) / look
        s = clustered_se(sample, sample_days)
        if m + FUTILITY_Z[i] * s < 0:
            return Status(n, _r(m), _r(s), look, None, "futility",
                          f"Stopped at {look} trades: {m:+.3f}R ± {s:.3f}, upper bound below zero. "
                          "Not worth trading with these costs.")
        if m - SUCCESS_Z[i] * s > 0:
            return Status(n, _r(m), _r(s), look, None, "success",
                          f"Stopped at {look} trades: {m:+.3f}R ± {s:.3f}, lower bound above zero.")
    last = LOOKS[reached[-1]]
    if last == LOOKS[-1]:
        return Status(n, _r(mean), _r(se), last, None, "inconclusive",
                      f"Ended at {last} trades without a decision: the edge, if any, is too small to rely on.")
    return Status(n, _r(mean), _r(se), last, next_look, "continue",
                  f"Look at {last} trades passed with no decision; next look at {next_look}.")


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 4)


def counts(row: dict[str, Any]) -> bool:
    """A journal row the forward test counts: a finished, real grade-A trade since registration."""
    return (row.get("grade") == "A" and row.get("r") is not None and not row.get("practice")
            and ist_day(int(row["alert_ts"])) >= REGISTERED_DAY)


def forward_status(option_rows: list[dict[str, Any]], outcomes: list[dict[str, Any]], instrument: str,
                   cost_bps: float = 0.0) -> Status:
    """The protocol's verdict on the journal so far, for the instrument the user trades."""
    if instrument == "options":
        rows = sorted((r for r in option_rows if counts(r)), key=lambda r: r["alert_ts"])
        status = judge([float(r["r"]) for r in rows], [ist_day(r["alert_ts"]) for r in rows])
        return _with_coverage(status, len(rows), sum(1 for r in outcomes if counts(r)))
    rows = sorted((r for r in outcomes if counts(r)), key=lambda r: r["alert_ts"])
    values = [float(r["r"]) - cost_bps / 1e4 * r["entry"] / abs(r["entry"] - r["stop"]) for r in rows]
    return judge(values, [ist_day(r["alert_ts"]) for r in rows])


def _with_coverage(status: Status, priced: int, trades: int) -> Status:
    """Options only: how many of the finished grade-A trades had an option result to judge."""
    trades = max(trades, priced)
    missing = trades - priced
    text = status.text
    if missing:
        text = f"{text} {missing} of {trades} grade-A trades had no option quote and are left out."
    return replace(status, coverage=(priced, trades), text=text)
