"""Risk profiles: three ways to trade the same grade-A plans (0.11.0).

* **Careful** (safe bets): only plans in the *critical* tier for your instrument (its own stop clears the costs with
  margin, before 15:00); at most 2 a day; no new trade once the day's closed trades reach -2R; exit at 2R with the
  stop moved to the entry once the trade is 1R up.
* **Tested** (the default): the registered plan as it is: critical and high, 2R, no caps.
* **Bold** (high risk): the plans Tested takes, held for 3R; up to 6 a day; no new trade after -3R.

Measured on the two held-out years as the app runs them (``scripts/profile_study.py``, ``evidence.PROFILE_RECORD``):
after futures costs Careful made +0.10R ± 0.09 a trade at 0.4 a day, Tested +0.05R ± 0.05 at 1 a day, Bold
+0.06R ± 0.06 at 0.9 a day. None is told apart from zero or from the others: a profile changes how often you trade
and how a bad day looks, not the edge. Bold as first planned also took plans whose costs exceed their edge and lost
0.22R a trade (worst day -39R); the app's Bold never takes those.

Nothing here changes an alert's grade, plan, cost estimate or tier, or the forward test, which keeps scoring every
grade-A plan at 2R whatever the profile: the verdict rides on the alert and gates only its buzz
(``priority.Router``); the profile's own exit is followed by a separate tracker, journalled as ``profile_outcome``.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

from .config import NSE_CLOSE_MIN
from .evaluate import EvalConfig
from .evidence import COST_NEGATIVE_A, GRADE_EDGE_R, PROFILE_RECORD
from .journal import Journal, PlanTracker
from .models import Bar
from .timeutil import ist_day

PROFILE_KEYS = ("careful", "tested", "bold")
DEFAULT_PROFILE = "tested"
TESTED_EXIT_R = 2.0
CROWD_WINDOW_SEC = 15 * 60
MEASURED = ("futures", "cash")  # options have no price history to replay a profile on


@dataclass(frozen=True, slots=True)
class Exit:
    name: str
    target_r: float = TESTED_EXIT_R
    break_even_r: float | None = None

    @property
    def tested(self) -> bool:
        return self.target_r == TESTED_EXIT_R and self.break_even_r is None

    def levels(self, entry: float, stop: float, bull: bool) -> dict[str, Any]:
        risk = abs(entry - stop)
        sign = 1.0 if bull else -1.0
        move = None if self.break_even_r is None else round(entry + sign * self.break_even_r * risk, 2)
        return {"name": self.name, "target_r": self.target_r, "target": round(entry + sign * self.target_r * risk, 2),
                "break_even_at": move}


@dataclass(frozen=True, slots=True)
class Profile:
    key: str
    label: str
    tiers: tuple[str, ...]          # the tiers of grade-A plans it takes
    exit: Exit
    max_trades: int | None = None   # a day
    day_stop_r: float | None = None  # no new trade once today's closed trades are at or below this (after costs)
    blurb: str = ""

    @property
    def gates(self) -> bool:
        """Whether its verdict can hold a buzz back. Tested routes exactly as the tiers do (0.10.2)."""
        return self.key != DEFAULT_PROFILE


PROFILES: dict[str, Profile] = {
    "careful": Profile("careful", "Careful", ("critical",), Exit("2R, stop to entry at +1R", 2.0, 1.0), 2, -2.0,
                       "Safe bets: only plans whose own stop clears the costs with margin, before 15:00; two a day; "
                       "out for the day at -2R; the stop goes to the entry once +1R."),
    "tested": Profile("tested", "Tested", ("critical", "high"), Exit("2R (as tested)"), None, None,
                      "The registered plan, unchanged: every grade-A plan whose costs leave an edge, 2R, no caps."),
    "bold": Profile("bold", "Bold", ("critical", "high"), Exit("3R", 3.0), 6, -3.0,
                    "High risk: the same plans as Tested held for 3R; up to six a day; out for the day at -3R."),
}


def record_text(key: str, instrument: str) -> str:
    """The profile's measured record, in one sentence."""
    rows = PROFILE_RECORD[key]
    basis = instrument if instrument in rows else "futures"
    n, per_day, mean, se, design, earlier, full, drawdown, worst_day, _, lost = rows[basis]
    note = "" if basis == instrument else " (options: no price history to replay it on, futures shown)"
    return (f"Two held-out years after {basis} costs{note}: {mean:+.2f}R ± {se:.2f} a trade ({design:+.2f} and "
            f"{earlier:+.2f} by year) over {n} trades, {per_day:.1f} a day; {lost:.0%} of its trades lost money "
            f"after costs, {full:.0%} the whole stop; worst day {worst_day:+.1f}R, worst run {drawdown:+.1f}R. "
            "Not told apart from zero.")


def describe(instrument: str, risk_per_trade: float = 0.0) -> list[dict[str, Any]]:
    """The three profiles for a settings screen or /profile: rules, measured record, rupees at your risk per trade."""
    out = []
    for p in PROFILES.values():
        rows = PROFILE_RECORD[p.key]
        basis = instrument if instrument in rows else "futures"
        worst_day, drawdown = rows[basis][8], rows[basis][7]
        money = None
        if risk_per_trade > 0:
            money = {"worst_day": round(worst_day * risk_per_trade), "worst_run": round(drawdown * risk_per_trade),
                     "day_limit": None if p.day_stop_r is None else round(p.day_stop_r * risk_per_trade)}
        out.append({"key": p.key, "label": p.label, "blurb": p.blurb, "tiers": list(p.tiers), "exit": p.exit.name,
                    "max_trades": p.max_trades, "day_stop_r": p.day_stop_r, "record": record_text(p.key, instrument),
                    "basis": basis, "rupees": money})
    return out


class ProfileDesk:
    """The chosen profile's trading day: which plan alerts it takes under its caps, and how they end at its exit."""

    def __init__(self, key: str = DEFAULT_PROFILE, instrument: str = "options", journal: Journal | None = None,
                 close_min: int = NSE_CLOSE_MIN, risk_per_trade: float = 0.0) -> None:
        if key not in PROFILES:
            raise ValueError(f"profile must be one of {PROFILE_KEYS}")
        self.profile = PROFILES[key]
        self.instrument = instrument
        self.journal = journal
        self.risk_per_trade = risk_per_trade
        exit_ = self.profile.exit
        self.tracker = None if exit_.tested else PlanTracker(None, EvalConfig(rr=exit_.target_r), close_min,
                                                             exit_.break_even_r)
        self.day: int | None = None
        self.taken: list[tuple[str, int]] = []
        self.closed: dict[tuple[str, int], float] = {}  # today's finished trades, R after the instrument's costs
        self._costs: dict[tuple[str, int], float] = {}
        self._grade_a: deque[int] = deque()

    # ----- alerts ---------------------------------------------------------------------------------------------
    def crowd(self, ts: int) -> int:
        """Grade-A plans in the 15 minutes before ``ts``, whatever their tier (the checklist's crowding)."""
        while self._grade_a and self._grade_a[0] < ts - CROWD_WINDOW_SEC:
            self._grade_a.popleft()
        return sum(1 for t in self._grade_a if t < ts)

    def take_crowd(self, other: ProfileDesk) -> None:
        """On a switch of profile: the grade-A plans already seen, which belong to the market, not the profile."""
        self._grade_a = deque(other._grade_a)

    def judge(self, alert: dict[str, Any]) -> dict[str, Any]:
        """The alert with this profile's verdict; alerts without a trade plan pass through unchanged."""
        if not alert.get("plan") or alert.get("entry") is None or alert.get("stop") is None:
            return alert
        ts = int(alert["ts"])
        if ist_day(ts) != self.day:
            self.day, self.taken, self.closed = ist_day(ts), [], {}
        verdict = self._verdict(alert)
        if alert.get("grade") == "A":
            self._grade_a.append(ts)
        if verdict["takes"]:
            key = (str(alert["symbol"]), ts)
            self.taken.append(key)
            self._costs[key] = verdict["cost_r"] or 0.0
            if self.tracker is not None:
                self.tracker.watch(alert)
        return {**alert, "profile": verdict}

    def _verdict(self, alert: dict[str, Any]) -> dict[str, Any]:
        p = self.profile
        bull = alert.get("direction") == "bull"
        row = ((alert.get("costs") or {}).get("rows") or {}).get(self.instrument) or {}
        cost_r = row.get("cost_r")
        closed_r = round(sum(self.closed.values()), 2)
        takes, reason = self._decide(alert, closed_r)
        risk = None
        if self.risk_per_trade > 0:
            risk = {"per_trade": round(self.risk_per_trade),
                    "day_limit": None if p.day_stop_r is None else round(-p.day_stop_r * self.risk_per_trade)}
        return {"key": p.key, "label": p.label, "takes": takes, "gates": p.gates, "reason": reason,
                "exit": p.exit.levels(float(alert["entry"]), float(alert["stop"]), bull),
                "trades_today": len(self.taken) + (1 if takes else 0), "max_trades": p.max_trades,
                "closed_r": closed_r, "day_stop_r": p.day_stop_r, "cost_r": cost_r, "risk": risk}

    def _decide(self, alert: dict[str, Any], closed_r: float) -> tuple[bool, str]:
        p = self.profile
        grade, tier = alert.get("grade"), str(alert.get("tier", "low"))
        if grade != "A":
            edge = GRADE_EDGE_R.get(str(grade))
            before = f" ({edge:+.3f}R before costs, under typical costs)" if edge is not None else ""
            return False, f"{p.label} takes grade-A plans only; this is grade {grade}{before}"
        if tier not in p.tiers:
            if tier == "medium":
                lost = COST_NEGATIVE_A.get(self.instrument, COST_NEGATIVE_A["futures"])[0]
                return False, f"its costs leave no edge (medium): plans like it made {lost:+.2f}R a trade after costs"
            if tier == "low":
                return False, "at or after the 15:25 square-off, or not a tradeable plan (low)"
            return False, f"{p.label} takes {' and '.join(p.tiers)} plans only; this one is {tier}"
        if p.max_trades is not None and len(self.taken) >= p.max_trades:
            return False, f"{p.label}'s {p.max_trades} trades for today are taken"
        if p.day_stop_r is not None and closed_r <= p.day_stop_r:
            return False, (f"today's closed trades are at {closed_r:+.1f}R; "
                           f"{p.label} stops the day at {p.day_stop_r:+.0f}R")
        return True, f"{p.label} takes it: exit {p.exit.name}"

    def restore(self, rows: list[dict[str, Any]], now: int) -> None:
        """After a restart mid-session: today's journal rows give back this profile's trades taken, their closed R,
        and the ones still open, which it follows again from here. Another profile's trades do not count."""
        today = ist_day(now)
        self.day, self.taken, self.closed = today, [], {}
        still_open: dict[tuple[str, int], dict[str, Any]] = {}
        for row in rows:
            ts = int(row.get("ts", 0))
            if row.get("kind") != "alert" or ist_day(ts) != today:
                continue
            if row.get("grade") == "A" and row.get("plan"):
                self._grade_a.append(ts)
            verdict = row.get("profile") or {}
            if verdict.get("key") == self.profile.key and verdict.get("takes"):
                key = (str(row["symbol"]), ts)
                self.taken.append(key)
                self._costs[key] = verdict.get("cost_r") or 0.0
                still_open[key] = row
        for row in rows:
            key = (str(row.get("symbol")), int(row.get("alert_ts", 0)))
            if row.get("kind") != "profile_outcome" or row.get("profile") != self.profile.key or key not in still_open:
                continue
            del still_open[key]
            self._costs.pop(key, None)
            if row.get("net_r") is not None:
                self.closed[key] = float(row["net_r"])
        if self.tracker is not None:
            for row in still_open.values():
                self.tracker.watch(row)

    # ----- the profile's own exit -----------------------------------------------------------------------------
    def on_bar(self, bar: Bar) -> list[dict[str, Any]]:
        return self._settle(self.tracker.on_bar(bar)) if self.tracker is not None else []

    def expire(self, now: int, last_price: Any) -> list[dict[str, Any]]:
        return self._settle(self.tracker.expire(now, last_price)) if self.tracker is not None else []

    def _settle(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for row in rows:
            key = (str(row["symbol"]), int(row["alert_ts"]))
            net = None if row["r"] is None else round(row["r"] - self._costs.pop(key, 0.0), 3)
            if net is not None and ist_day(int(row["alert_ts"])) == self.day:
                self.closed[key] = net
            out.append({**row, "profile": self.profile.key, "exit": self.profile.exit.name, "net_r": net,
                        "instrument": self.instrument})
            if self.journal is not None:
                self.journal.write("profile_outcome", row["exit_ts"], out[-1])
        return out

    def status(self) -> dict[str, Any]:
        p = self.profile
        return {"key": p.key, "label": p.label, "trades_today": len(self.taken), "max_trades": p.max_trades,
                "closed_r": round(sum(self.closed.values()), 2), "day_stop_r": p.day_stop_r,
                "open": self.tracker.pending() if self.tracker is not None else 0}
