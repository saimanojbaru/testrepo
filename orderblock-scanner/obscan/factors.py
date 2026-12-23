"""Every factor the app can see when a plan fires, what the tests found, and this plan's value of each (0.11.0).

The checklist on a plan card is built here, in three groups:

* **decides**: part of the grade, the plan or the tier. Each was tested and kept (README, "Setup grade" and
  "Why the grade-A alerts lost money").
* **context**: measured on the two held-out years with a contrast fixed before the run
  (``scripts/profile_study.py``, ``evidence.FACTOR_TESTS``). None held up in both years, so each is shown and
  never used to pick a trade: a factor that has not held up out of sample is noise with a story.
* **not measured**: matters to a trade, but the app has no history of it to test (news, the F&O ban list, order
  flow...). Yours to check.

``ContextBook`` keeps each watched symbol's day so far and its last 20 sessions from the 1-minute bars (warm-up and
live). It reads bars and changes nothing; only the checklist reads it.
"""

from __future__ import annotations

import statistics
from array import array
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from .calendar import expiries_on
from .config import NSE_CLOSE_MIN, NSE_OPEN_MIN
from .evidence import FACTOR_TESTS, LATE_ENTRY_A, LIQUID_TURNOVER_CR
from .insights import CHECK_LABELS
from .models import Bar
from .sectors import sector_of
from .timeutil import ist_day, ist_seconds_of_day

PAST_DAYS = 20
RVOL_DAYS, RVOL_MIN_DAYS = 10, 3  # relative volume: today so far over the mean of the last 10 days to the same minute
NIFTY = "NIFTY"
LOOKBACK_MIN = 15
EPOCH_ORDINAL = date(1970, 1, 1).toordinal()
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
GROUPS = ("decides", "context", "not measured")


@dataclass(frozen=True, slots=True)
class Factor:
    key: str
    name: str
    group: str        # one of GROUPS
    note: str = ""    # what the tests found, or why it cannot be tested


def _tested(key: str) -> str:
    d1, z1, d2, z2, _, _ = FACTOR_TESTS[key]
    return f"with it vs without: {d1:+.2f}R (z {z1:+.1f}) in the design year, {d2:+.2f}R (z {z2:+.1f}) the year before"


_LATE = LATE_ENTRY_A[1]
INVENTORY: tuple[Factor, ...] = (
    Factor("fresh", "Zone untested (first touch)", "decides", "retests were never above grade C in the calibration"),
    Factor("time", CHECK_LABELS["time"], "decides", "grade A needs it; earlier touches did worse"),
    Factor("core", "2 of 3: fast-timeframe zone, VWAP side, room to 2R", "decides", "grade A needs two"),
    Factor("costs", "Stop wide enough to cover your instrument's costs", "decides",
           "plans whose costs exceed the edge lost 0.30R a trade after futures costs (tier medium)"),
    Factor("clock", "Before 15:00 for critical, before 15:25 at all", "decides",
           "after 15:25 a plan closes as it opens (0R before costs)"),
    Factor("speed", "Entry within a minute of the alert", "decides",
           f"one minute late cost {-_LATE[3]:.3f}R of the {LATE_ENTRY_A[0][1]:.3f}R edge"),
    Factor("bear", "Direction: supply (short) vs demand (long)", "context", _tested("bear")),
    Factor("all_checks", "All three core checks, not two", "context", _tested("all_checks")),
    Factor("nifty_expiry", "NIFTY weekly expiry day", "context", _tested("nifty_expiry")),
    Factor("monthly_expiry", "Monthly expiry (stock options)", "context", _tested("monthly_expiry")),
    Factor("big_gap", "Gap at the open of 50 bp or more", "context", _tested("big_gap")),
    Factor("against_move", "Against the stock's move since the open by 1%+", "context", _tested("against_move")),
    Factor("high_rvol", "Volume 1.5x usual for the time of day", "context", _tested("high_rvol")),
    Factor("quiet_nifty", "NIFTY's range so far under 0.5%", "context", _tested("quiet_nifty")),
    Factor("high_vix", "India VIX in the top third of its year", "context", _tested("high_vix")),
    Factor("at_extreme", "At the day's extreme (buying the low, selling the high)", "context",
           _tested("at_extreme") + "; 13 alerts in all"),
    Factor("wide_yesterday", "Yesterday's range 1.5x its 20-day median", "context", _tested("wide_yesterday")),
    Factor("liquid", f"Turnover above Rs {LIQUID_TURNOVER_CR:.0f} cr a day", "context", _tested("liquid")),
    Factor("heavyweight", "Weighs 5%+ of an index", "context", _tested("heavyweight")),
    Factor("crowded", "2+ other grade-A plans in the last 15 minutes", "context", _tested("crowded")),
    Factor("nifty15_with", "NIFTY's last 15 minutes with the plan by 5 bp+", "context", _tested("nifty15_with")),
    Factor("weekday", "Day of the week", "context", "no day stood out in both years (README table)"),
    Factor("sector", "Sector", "context", "no sector stood out in both years (README table)"),
    Factor("regime", "Calm, normal or volatile day (NIFTY range)", "context",
           "0.7.0: +0.09, +0.15, +0.19R before costs; not separated beyond the errors"),
    Factor("trend", "Higher-timeframe trend, breadth, relative strength", "context",
           "tested at calibration: no difference, so left out of the grade"),
    Factor("news", "News, results, corporate announcements", "not measured",
           "no history of them in the data; Settings > events warns on dates you enter"),
    Factor("ban", "F&O ban list", "not measured", "a stock in its ban period takes no new F&O positions: check NSE"),
    Factor("macro", "RBI, budget, CPI, Fed days", "not measured", "enter them as events; the backtest never saw them"),
    Factor("global", "Global cues: GIFT Nifty, US and Asian markets, crude, rupee", "not measured",
           "no history in the app"),
    Factor("flows", "FII and DII flows", "not measured", "published after the close; no intraday history"),
    Factor("orderflow", "Order book and trade sizes", "not measured",
           "the broker feeds carry none; the Flow tab's heavy minutes are an estimate"),
    Factor("option_history", "Option IV and open-interest history", "not measured",
           "live only: option results were modelled, not replayed from quotes"),
)
FACTORS: Mapping[str, Factor] = {f.key: f for f in INVENTORY}


@dataclass(frozen=True, slots=True)
class _Day:
    day: int
    open: float
    high: float
    low: float
    close: float
    value: float  # traded value, rupees (close x volume)


class ContextBook:
    """Each watched symbol's day so far and its last ``PAST_DAYS`` sessions, from closed 1-minute bars. Kept apart
    from the Flow tab's book on purpose: nothing an alert carries may depend on that tab."""

    def __init__(self, open_min: int = NSE_OPEN_MIN, close_min: int = NSE_CLOSE_MIN) -> None:
        self.open_min = open_min
        self.minutes = close_min - open_min
        self._today: dict[str, _Day] = {}
        self._past: dict[str, deque[_Day]] = {}
        self._recent: dict[str, deque[tuple[int, float]]] = {}  # (bar start, close), the last LOOKBACK_MIN+1
        self._last_start: dict[str, int] = {}
        self._vol: dict[str, tuple[int, array, float, int]] = {}  # (day, volume to each minute, total, last minute)
        self._vol_past: dict[str, deque[array]] = {}

    def on_bar(self, bar: Bar) -> None:
        if bar.tf != 1 or bar.start <= self._last_start.get(bar.symbol, -1):
            return  # the warm-up's last minute and the first live one can be the same bar
        self._last_start[bar.symbol] = bar.start
        day = ist_day(bar.start)
        cur = self._today.get(bar.symbol)
        if cur is None or cur.day != day:
            if cur is not None:
                self._past.setdefault(bar.symbol, deque(maxlen=PAST_DAYS)).append(cur)
            cur = _Day(day, bar.open, bar.high, bar.low, bar.close, 0.0)
        cur = replace(cur, high=max(cur.high, bar.high), low=min(cur.low, bar.low), close=bar.close,
                      value=cur.value + bar.close * bar.volume)
        self._today[bar.symbol] = cur
        recent = self._recent.setdefault(bar.symbol, deque(maxlen=LOOKBACK_MIN + 1))
        recent.append((bar.start, bar.close))
        self._add_volume(bar, day)

    def _add_volume(self, bar: Bar, day: int) -> None:
        minute = ist_seconds_of_day(bar.start) // 60 - self.open_min
        if not 0 <= minute < self.minutes:
            return
        held = self._vol.get(bar.symbol)
        if held is None or held[0] != day:
            if held is not None and held[2] > 0:
                self._vol_past.setdefault(bar.symbol, deque(maxlen=RVOL_DAYS)).append(_filled(held[1]))
            held = (day, array("d", bytes(8 * self.minutes)), 0.0, -1)
        _, cum, total, _ = held
        total += bar.volume
        cum[minute] = total
        self._vol[bar.symbol] = (day, cum, total, minute)

    def rvol(self, symbol: str, ts: int) -> float | None:
        """Today's volume so far over the mean of the last ten sessions' volume to the same minute."""
        held, past = self._vol.get(symbol), self._vol_past.get(symbol, ())
        if held is None or held[0] != ist_day(ts) or held[3] < 0 or len(past) < RVOL_MIN_DAYS:
            return None
        usual = statistics.fmean(p[held[3]] for p in past)
        return held[2] / usual if usual > 0 else None

    def facts(self, symbol: str, ts: int, bull: bool) -> dict[str, float | None]:
        """The context values the study measured, for a plan on ``symbol`` at ``ts`` (None: not known here)."""
        sign = 1.0 if bull else -1.0
        out: dict[str, float | None] = dict.fromkeys(
            ("gap_bp", "move_bp", "location", "prior_range_x", "turnover_cr", "nifty_range_pct", "nifty15_bp"))
        out["rvol"] = self.rvol(symbol, ts)
        today, past = self._today.get(symbol), list(self._past.get(symbol, ()))
        if today is not None and today.day == ist_day(ts):
            if past:
                out["gap_bp"] = sign * (today.open / past[-1].close - 1) * 1e4
            out["move_bp"] = sign * (today.close / today.open - 1) * 1e4
            if today.high > today.low:
                out["location"] = ((today.close - today.low) if bull else (today.high - today.close)) / (
                    today.high - today.low)
        ranges = [(d.high - d.low) / d.close for d in past if d.close > 0]
        if len(ranges) >= 5 and statistics.median(ranges) > 0:
            out["prior_range_x"] = ranges[-1] / statistics.median(ranges)
        if len(past) >= 5:
            out["turnover_cr"] = statistics.median(d.value for d in past) / 1e7
        nifty = self._today.get(NIFTY)
        if nifty is not None and nifty.day == ist_day(ts) and nifty.open > 0:
            out["nifty_range_pct"] = (nifty.high - nifty.low) / nifty.open * 100
        recent = self._recent.get(NIFTY, deque())
        if len(recent) >= 2:
            (first_ts, first), (last_ts, last) = recent[0], recent[-1]
            if last_ts - first_ts >= LOOKBACK_MIN * 60 and ist_day(last_ts) == ist_day(ts) and first > 0:
                out["nifty15_bp"] = sign * (last / first - 1) * 1e4
        return out


def _filled(cum: array) -> array:
    """A day's volume-to-minute with the minutes that had no bar carried forward from the one before."""
    out, last = array("d", cum), 0.0
    for i, v in enumerate(out):
        last = max(last, v)
        out[i] = last
    return out


def _yes(value: bool | None) -> str:
    return "n/a" if value is None else "yes" if value else "no"


def _num(value: float | None, unit: str, places: int = 0) -> str:
    return "n/a" if value is None else f"{value:+.{places}f}{unit}" if unit == " bp" else f"{value:.{places}f}{unit}"


def _context_rows(alert: dict[str, Any], f: Mapping[str, Any]) -> list[tuple[str, str, bool | None]]:
    """(factor, this plan's value, whether it has the factor) for each measured context factor."""
    checks = alert.get("checks") or {}
    day = ist_day(int(alert["ts"]))
    expiries = expiries_on(day)
    loc, rvol, vix = f.get("location"), f.get("rvol"), f.get("vix_pct")
    return [
        ("bear", "short (supply)" if alert.get("direction") == "bear" else "long (demand)",
         alert.get("direction") == "bear"),
        ("all_checks", f"{sum(1 for k in ('tf_low', 'vwap', 'room') if checks.get(k))} of 3",
         all(checks.get(k) for k in ("tf_low", "vwap", "room"))),
        ("nifty_expiry", "yes" if "NIFTY" in expiries else "no", "NIFTY" in expiries),
        ("monthly_expiry", "yes" if "stock options" in expiries else "no", "stock options" in expiries),
        ("big_gap", _num(f.get("gap_bp"), " bp"), None if f.get("gap_bp") is None else abs(f["gap_bp"]) >= 50),
        ("against_move", _num(f.get("move_bp"), " bp"), None if f.get("move_bp") is None else f["move_bp"] <= -100),
        ("high_rvol", _num(rvol, "x", 1), None if rvol is None else rvol >= 1.5),
        ("quiet_nifty", _num(f.get("nifty_range_pct"), "%", 2),
         None if f.get("nifty_range_pct") is None else f["nifty_range_pct"] < 0.5),
        ("high_vix", "n/a" if vix is None else f"percentile {vix * 100:.0f}", None if vix is None else vix >= 2 / 3),
        ("at_extreme", "n/a" if loc is None else f"{loc:.2f} of the range from the plan's side",
         None if loc is None else loc <= 0.25),
        ("wide_yesterday", _num(f.get("prior_range_x"), "x", 1),
         None if f.get("prior_range_x") is None else f["prior_range_x"] >= 1.5),
        ("liquid", _num(f.get("turnover_cr"), " cr"),
         None if f.get("turnover_cr") is None else f["turnover_cr"] >= LIQUID_TURNOVER_CR),
        ("heavyweight", "yes" if f.get("heavy") else "no", bool(f.get("heavy"))),
        ("crowded", f"{int(f.get('crowd') or 0)} others", int(f.get("crowd") or 0) >= 2),
        ("nifty15_with", _num(f.get("nifty15_bp"), " bp"),
         None if f.get("nifty15_bp") is None else f["nifty15_bp"] > 5),
        ("weekday", WEEKDAYS[date.fromordinal(day + EPOCH_ORDINAL).weekday()], None),
        ("sector", sector_of(str(alert.get("symbol", ""))) or "n/a", None),
    ]


def _decides_rows(alert: dict[str, Any], instrument: str) -> list[tuple[str, str, bool | None]]:
    checks = alert.get("checks") or {}
    core = sum(1 for k in ("tf_low", "vwap", "room") if checks.get(k))
    row = ((alert.get("costs") or {}).get("rows") or {}).get(instrument) or {}
    net = row.get("net_r")
    minute = ist_seconds_of_day(int(alert["ts"])) // 60
    return [
        ("fresh", _yes(checks.get("fresh")), checks.get("fresh")),
        ("time", _yes(checks.get("time")), checks.get("time")),
        ("core", f"{core} of 3", core >= 2),
        ("costs", "not priced yet" if net is None else f"{net:+.2f}R after {instrument} costs (est.)",
         None if net is None else net > 0),
        ("clock", f"{minute // 60:02d}:{minute % 60:02d}", alert.get("tier") != "low"),
        ("speed", "yours: enter at once or skip it", None),
    ]


def checklist(alert: dict[str, Any], facts: Mapping[str, Any], instrument: str) -> list[dict[str, Any]]:
    """This plan's value of every factor the app can see, and whether the plan has it (None: not a yes/no, or not
    known here). Compact, for the alert and the journal; ``expand`` adds the names, groups and findings."""
    rows = [*_decides_rows(alert, instrument), *_context_rows(alert, facts)]
    return [{"key": key, "value": value, "has": has} for key, value, has in rows]


def expand(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The checklist in full: every factor in the inventory, in its order, with this plan's value where there is one."""
    values = {r["key"]: r for r in rows}
    return [{"key": f.key, "name": f.name, "group": f.group, "note": f.note,
             "value": values.get(f.key, {}).get("value"), "has": values.get(f.key, {}).get("has")}
            for f in INVENTORY]


def inventory_payload() -> list[dict[str, str]]:
    """The inventory for a screen: the app joins it with each plan's compact checklist."""
    return [{"key": f.key, "name": f.name, "group": f.group, "note": f.note} for f in INVENTORY]


def checklist_text(compact: list[dict[str, Any]]) -> str:
    """The checklist as plain lines, for Telegram: decides with a tick or cross, context values, the rest named."""
    rows = expand(compact)
    lines = []
    for group in GROUPS:
        part = [r for r in rows if r["group"] == group]
        if group == "decides":
            lines += [f"{'✓' if r['has'] else '✗' if r['has'] is False else '·'} {r['name']}: {r['value']}"
                      for r in part]
        elif group == "context":
            lines.append("Context (measured, not used): " + "; ".join(
                f"{r['name']} {r['value']}" for r in part if r["value"] not in (None, "n/a")))
        else:
            lines.append("Not measured, check yourself: " + ", ".join(r["name"] for r in part))
    return "\n".join(lines)
