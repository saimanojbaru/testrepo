"""The 0.11.0 risk-profile study: every factor the app can see when a grade-A plan fires, five exit plans, and three
risk profiles (Careful, Tested, Bold), measured on two years of alerts.

Fixed before the first run (the README's 0.11.0 section lists anything changed after it):

* **Factors.** Each new factor has one contrast, fixed in ``CONTRASTS``: the difference in mean R before costs
  between the alerts that have it and those that do not, on grade-A alerts, with errors clustered by trading day
  and by stock. A factor may enter a profile only if that difference clears ``|z| >= z_select`` (Bonferroni over
  the contrasts, two-sided 5%) on the held-out design year (ho) **and** has the same sign with ``z >= 1.645`` on
  the year before (oh). Every other factor is context: shown on the card, never used to pick a trade.
* **Exits.** Targets of 1R, 1.5R, 2R (the tested plan) and 3R, and 2R with the stop moved to the entry once the
  trade is 1R up; each paired with 2R on the same alerts. A profile may use another exit only if, on its own
  alerts, the paired difference against 2R is no worse than ``-EDGE_MARGIN_R`` in both ho and oh.
* **Profiles**, per instrument (futures, cash), with the app's own after-cost estimate and tier rules:
  Careful takes grade-A alerts in the *critical* tier (its own stop clears the costs with margin, before 15:00), at
  most 2 a day, and no new trade once the day's closed trades are at -2R; its exit is the passing exit with the
  fewest losing trades. Tested is the 0.10.2 default, *high* and *critical*, at 2R, no caps. Bold takes every
  grade-A alert before the square-off, whatever its cost estimate, at most 6 a day, stops the day at -3R; its exit
  is the passing exit with the largest target.

Changed after the first run (each is reported beside the fixed version, never in its place):

* ``bold_cost_positive``: Bold as planned took alerts whose own costs exceed the edge (the medium tier) and lost
  0.22R a trade after futures costs, its worst day -39R (a 2 bp stop costs 3R in charges). This variant keeps
  Bold's caps and exit rule but takes only the tiers Tested takes. It is the app's Bold; its numbers were seen
  before it was chosen.
* ``full_stop_share`` in the profile shapes: the share of trades that lost the whole stop (-1R before costs),
  because after costs a trade scratched at the entry also counts as losing.

Inputs as for ``scripts/factor_study.py``, plus ``--vix CSV`` (India VIX daily candles: day, open, high, low, close;
Upstox's public history, as ``scripts/vix_history.py`` fetches it). Run with ``python -I`` (the inputs are downloads):

    python -I scripts/profile_study.py --exports ev7 --bars ho=con1m --bars oh=oot/heldout --bars od=oot/design \\
        --nifty "ho=idx1m/Nifty 50.csv" --nifty oh=oot/idx/NIFTY.csv --nifty od=oot/idx/NIFTY.csv \\
        --vix vix_daily.csv --out profiles.json
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import statistics
import sys
from collections import defaultdict
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from obscan.costs import after_costs  # noqa: E402
from obscan.evaluate import EvalConfig, simulate_trade, two_way_se  # noqa: E402
from obscan.evidence import EDGE_MARGIN_R  # noqa: E402
from obscan.models import Bar, Direction  # noqa: E402
from obscan.priority import Classifier, heavyweight  # noqa: E402
from obscan.sectors import sector_of  # noqa: E402
from obscan.timeutil import ist_day, ist_seconds_of_day, session_close_ts  # noqa: E402

SAMPLES = ("ho", "oh", "od")
HELD_OUT = ("ho", "oh")
INSTRUMENTS = ("futures", "cash")
CLOSE_MIN = 15 * 60 + 30
TRADE_VALUE = 500_000.0  # the app's default position, as in the 0.10.2 study
CFG = EvalConfig(entry="close")
EPOCH_ORDINAL = date(1970, 1, 1).toordinal()
SWITCH = date(2025, 9, 1)  # NSE moved its expiries from Thursday to Tuesday
EXITS: dict[str, tuple[float, bool]] = {"1R": (1.0, False), "1.5R": (1.5, False), "2R": (2.0, False),
                                        "3R": (3.0, False), "2R, stop to entry at +1R": (2.0, True)}
TESTED_EXIT = "2R"
VIX_LOOKBACK = 252
RVOL_DAYS, MEDIAN_DAYS = 10, 20

Row = dict[str, Any]


def _flag(key: str, test: Callable[[Any], bool]) -> Callable[[Row], bool | None]:
    return lambda t: None if t.get(key) is None else test(t[key])


# name -> (what it compares, the alerts that have it); everything else is "the rest". Fixed before the first run.
CONTRASTS: dict[str, tuple[str, Callable[[Row], bool | None]]] = {
    "bear": ("a supply (bear) plan, against demand (bull)", lambda t: t["direction"] == "bear"),
    "all_checks": ("all three optional grade checks (5m zone, VWAP side, room), against two", lambda t: t["checks3"]),
    "nifty_expiry": ("NIFTY's weekly expiry day, against other days", lambda t: t["nifty_expiry"]),
    "monthly_expiry": ("the monthly expiry day (stock options), against other days", lambda t: t["monthly_expiry"]),
    "big_gap": ("the stock gapped 50 bp or more at the open, either way", _flag("gap_bp", lambda v: abs(v) >= 50)),
    "against_move": ("the plan runs against the stock's move since the open by 1% or more",
                     _flag("move_bp", lambda v: v <= -100)),
    "high_rvol": ("the stock has traded 1.5x its usual volume for the time of day or more",
                  _flag("rvol", lambda v: v >= 1.5)),
    "quiet_nifty": ("NIFTY's range so far is under 0.5% of its open", _flag("nifty_range_pct", lambda v: v < 0.5)),
    "high_vix": ("India VIX's previous close in the top third of its past year",
                 _flag("vix_pct", lambda v: v >= 2 / 3)),
    "at_extreme": ("price in the plan's best quarter of the day's range (buying near the low, selling high)",
                   _flag("location", lambda v: v <= 0.25)),
    "wide_yesterday": ("the stock's range yesterday was 1.5x its 20-day median or more",
                       _flag("prior_range_x", lambda v: v >= 1.5)),
    "liquid": ("the stock's 20-day median turnover is above its sample's median", lambda t: t.get("liquid")),
    "heavyweight": ("a stock at 5% or more of an index", lambda t: t["heavy"]),
    "crowded": ("two or more other grade-A alerts in the 15 minutes before", lambda t: t["crowd"] >= 2),
    "nifty15_with": ("NIFTY's last 15 minutes with the plan by more than 5 bp (the 0.10.2 candidate)",
                     _flag("nifty15_bp", lambda v: v > 5)),
}
# value -> buckets, for the context tables
DESCRIBE: dict[str, tuple[tuple[str, float, float], ...]] = {
    "gap_bp": (("against >50bp", -1e9, -50), ("against 0-50", -50, 0), ("with 0-50", 0, 50), ("with >50bp", 50, 1e9)),
    "move_bp": (("against >1%", -1e9, -100), ("against 0-1%", -100, 0), ("with 0-1%", 0, 100), ("with >1%", 100, 1e9)),
    "rvol": (("<0.8x", 0, 0.8), ("0.8-1.5x", 0.8, 1.5), ("1.5x+", 1.5, 1e9)),
    "nifty_range_pct": (("<0.5%", 0, 0.5), ("0.5-0.9%", 0.5, 0.9), ("0.9%+", 0.9, 1e9)),
    "vix_pct": (("bottom third", 0, 1 / 3), ("middle third", 1 / 3, 2 / 3), ("top third", 2 / 3, 1.01)),
    "location": (("best quarter", -1, 0.25), ("middle", 0.25, 0.75), ("worst quarter", 0.75, 2)),
    "prior_range_x": (("<0.8x", 0, 0.8), ("0.8-1.5x", 0.8, 1.5), ("1.5x+", 1.5, 1e9)),
    "weekday": tuple((name, i, i + 1) for i, name in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri"))),
    "crowd": (("alone", 0, 1), ("one other", 1, 2), ("2+ others", 2, 1e9)),
}


# ------------------------------------------------------------------ data

def day_text(ts: int) -> str:
    return date.fromordinal(ist_day(ts) + EPOCH_ORDINAL).isoformat()


def read_minutes(path: Path) -> dict[str, list[tuple[int, float, float, float, float, float]]]:
    """IST day -> (start, open, high, low, close, volume) a minute, oldest first."""
    out: dict[str, list[tuple[int, float, float, float, float, float]]] = defaultdict(list)
    with path.open() as f:
        rows = csv.reader(f)
        next(rows)
        for r in rows:
            ts = int(datetime.fromisoformat(r[0]).timestamp())
            out[r[0][:10]].append((ts, float(r[1]), float(r[2]), float(r[3]), float(r[4]),
                                   float(r[5]) if len(r) > 5 and r[5] else 0.0))
    for rows_ in out.values():
        rows_.sort()
    return out


def bars_of(symbol: str, minutes: list[tuple[int, float, float, float, float, float]]) -> list[Bar]:
    return [Bar(symbol, m[0], 1, m[1], m[2], m[3], m[4], m[5]) for m in minutes]


class Nifty:
    """NIFTY's minutes for one sample: closes by minute, each day's open and running range."""

    def __init__(self, path: Path) -> None:
        self.days = read_minutes(path)
        self.close = {m[0]: m[4] for rows in self.days.values() for m in rows}
        self.trading = sorted(self.days)
        self.running: dict[str, tuple[list[int], list[float], float]] = {}
        for d, rows in self.days.items():
            hi, lo, ranges = rows[0][2], rows[0][3], []
            for m in rows:
                hi, lo = max(hi, m[2]), min(lo, m[3])
                ranges.append(hi - lo)
            self.running[d] = ([m[0] for m in rows], ranges, rows[0][1])

    def range_pct(self, ts: int) -> float | None:
        starts, ranges, day_open = self.running.get(day_text(ts), ([], [], 0.0))
        k = bisect.bisect_right(starts, ts) - 1
        return ranges[k] / day_open * 100 if k >= 0 and day_open else None


def roll_back(d: date, trading: set[str]) -> date:
    """Back over holidays to a trading day; a date past the data's last day is left as it is (not known yet)."""
    first, last = min(trading), max(trading)
    if d.isoformat() > last:
        return d
    while d.isoformat() not in trading and d.isoformat() > first:
        d -= timedelta(days=1)
    return d


def weekly_expiry(d: date, trading: set[str]) -> date:
    """NIFTY's weekly expiry in the week of ``d``: Thursday before the switch, Tuesday after, back over holidays."""
    weekday = 3 if d < SWITCH else 1
    return roll_back(d + timedelta(days=(weekday - d.weekday()) % 7), trading)


def monthly_expiry(year: int, month: int, trading: set[str]) -> date:
    last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    weekday = 3 if last < SWITCH else 1
    while last.weekday() != weekday:
        last -= timedelta(days=1)
    return roll_back(last, trading)


class Vix:
    def __init__(self, path: Path | None) -> None:
        self.days: list[str] = []
        self.closes: list[float] = []
        if path is None:
            return
        with path.open() as f:
            for r in csv.DictReader(f):
                self.days.append(r["day"])
                self.closes.append(float(r["close"]))

    def percentile(self, day: str) -> float | None:
        """Where the previous session's close sits among the year of closes before it (0 lowest, 1 highest)."""
        k = bisect.bisect_left(self.days, day) - 1
        if k < VIX_LOOKBACK:
            return None
        value, past = self.closes[k], self.closes[k - VIX_LOOKBACK:k]
        return sum(1 for c in past if c < value) / len(past)


# ------------------------------------------------------------------ exits

def simulate(bars: list[Bar], i: int, bull: bool, entry: float, stop: float, r_target: float,
             break_even: bool) -> tuple[int, float]:
    """(exit start, R) for one exit plan; the tested simulator itself unless the stop moves to the entry at +1R."""
    risk = abs(entry - stop)
    target = entry + (r_target * risk if bull else -r_target * risk)
    if not break_even:
        exit_ts, r, _ = simulate_trade(bars, i, Direction.BULL if bull else Direction.BEAR, entry, stop, target,
                                       CFG, CLOSE_MIN, False)
        return exit_ts, r
    day = ist_day(bars[i].start)
    last_exit = session_close_ts(bars[i].start, CLOSE_MIN) - CFG.exit_before_close_min * 60
    trigger = entry + (risk if bull else -risk)
    current, armed = stop, False
    exit_ts, exit_price = bars[i].end, bars[i].close
    for b in bars[i + 1:]:  # the tested simulator's loop, with a moving stop (moved from the next minute on)
        if ist_day(b.start) != day or b.end > last_exit or (b.start - bars[i].start) >= CFG.max_hold_min * 60:
            break
        if (b.low <= current) if bull else (b.high >= current):
            return b.end, ((current - entry) if bull else (entry - current)) / risk
        if (b.high >= target) if bull else (b.low <= target):
            return b.end, abs(target - entry) / risk
        if not armed and ((b.high >= trigger) if bull else (b.low <= trigger)):
            armed, current = True, entry
        exit_ts, exit_price = b.end, b.close
    return exit_ts, ((exit_price - entry) if bull else (entry - exit_price)) / risk


# ------------------------------------------------------------------ factors

def annotate_symbol(rows: list[Row], minutes: dict[str, list[tuple[int, float, float, float, float, float]]],
                    nifty: Nifty, vix: Vix, trading: set[str], monthly: set[date]) -> list[Row]:
    days = sorted(minutes)
    position = {d: k for k, d in enumerate(days)}
    cache: dict[str, tuple[float, float, list[int], list[float]]] = {}

    def daily(d: str) -> tuple[float, float, list[int], list[float]]:
        """A day's range (share of its close), turnover, minute of each bar, cumulative volume."""
        if d not in cache:
            ms, cum, run = minutes[d], [], 0.0
            for m in ms:
                run += m[5]
                cum.append(run)
            cache[d] = ((max(m[2] for m in ms) - min(m[3] for m in ms)) / ms[-1][4], sum(m[4] * m[5] for m in ms),
                        [ist_seconds_of_day(m[0]) // 60 for m in ms], cum)
        return cache[d]

    out = []
    for t in rows:
        d = day_text(t["entry_ts"])
        today = minutes.get(d, [])
        starts = [m[0] for m in today]
        i0 = bisect.bisect_left(starts, t["entry_ts"])
        if i0 >= len(today) or starts[i0] != t["entry_ts"]:
            continue
        bull, k = t["direction"] == "bull", position[d]
        sign = 1 if bull else -1
        past = days[max(0, k - MEDIAN_DAYS):k]
        prev = minutes[past[-1]] if past else None
        close_now = today[i0][4]
        hi, lo = max(m[2] for m in today[:i0 + 1]), min(m[3] for m in today[:i0 + 1])
        minute = ist_seconds_of_day(t["entry_ts"]) // 60
        vol_now = daily(d)[3][i0]
        usual = []
        for x in past[-RVOL_DAYS:]:
            _, _, mins, cum = daily(x)
            j = bisect.bisect_right(mins, minute) - 1
            if j >= 0 and cum[j] > 0:
                usual.append(cum[j])
        ranges = [daily(x)[0] for x in past]
        turnover = [daily(x)[1] for x in past]
        n_now, n_before = nifty.close.get(t["entry_ts"]), nifty.close.get(t["entry_ts"] - 15 * 60)
        bars = bars_of(t["symbol"], today)
        exits = {name: simulate(bars, i0, bull, t["entry"], t["stop"], r_t, be) for name, (r_t, be) in EXITS.items()}
        out.append({
            **t, "date": d, "weekday": date.fromisoformat(d).weekday(), "sector": sector_of(t["symbol"]),
            "alert_min": ist_seconds_of_day(t["entry_ts"] + 60) // 60,
            "checks3": all(t["checks"].get(c) for c in ("tf_low", "vwap", "room")),
            "nifty_expiry": weekly_expiry(date.fromisoformat(d), trading).isoformat() == d,
            "monthly_expiry": date.fromisoformat(d) in monthly,
            "gap_bp": sign * (today[0][1] / prev[-1][4] - 1) * 1e4 if prev else None,
            "move_bp": sign * (close_now / today[0][1] - 1) * 1e4,
            "rvol": vol_now / statistics.fmean(usual) if len(usual) >= 3 else None,
            "nifty_range_pct": nifty.range_pct(t["entry_ts"]),
            "nifty15_bp": sign * (n_now / n_before - 1) * 1e4 if n_now and n_before else None,
            "vix_pct": vix.percentile(d),
            "location": ((close_now - lo) if bull else (hi - close_now)) / (hi - lo) if hi > lo else None,
            "prior_range_x": ranges[-1] / statistics.median(ranges) if len(ranges) >= 5 and statistics.median(ranges)
            else None,
            "turnover_cr": statistics.median(turnover) / 1e7 if len(turnover) >= 5 else None,
            "heavy": heavyweight(t["symbol"]) is not None,
            **{f"r[{name}]": r for name, (_, r) in exits.items()},
            **{f"exit_ts[{name}]": ts for name, (ts, _) in exits.items()},
        })
    return out


def add_sample_flags(rows: list[Row]) -> None:
    """Flags that need the whole sample: crowding and the liquidity split."""
    starts = sorted(t["entry_ts"] for t in rows if t["grade"] == "A")
    for t in rows:
        t["crowd"] = (bisect.bisect_right(starts, t["entry_ts"]) - bisect.bisect_left(starts, t["entry_ts"] - 15 * 60)
                      - (1 if t["grade"] == "A" else 0))
    known = [t["turnover_cr"] for t in rows if t["grade"] == "A" and t["turnover_cr"] is not None]
    middle = statistics.median(known) if known else None
    for t in rows:
        t["liquid"] = None if middle is None or t["turnover_cr"] is None else t["turnover_cr"] >= middle


def add_costs(rows: list[Row]) -> None:
    """The app's own after-cost estimate and tier for each alert, per instrument, at the alert's minute."""
    for t in rows:
        costs = after_costs(t["grade"], t["entry"], t["stop"], TRADE_VALUE)
        for inst in INSTRUMENTS:
            t[f"cost[{inst}]"] = costs["rows"][inst]["cost_r"]
            t[f"tier[{inst}]"] = Classifier(inst).tag({"kind": "zone_touched", "symbol": t["symbol"],
                                                       "ts": t["entry_ts"] + 60, "plan": "study",
                                                       "grade": t["grade"], "costs": costs})["tier"]


# ------------------------------------------------------------------ statistics

def _cluster_var(psi: list[float], clusters: list[Any]) -> float:
    sums: dict[Any, float] = defaultdict(float)
    for p, c in zip(psi, clusters, strict=True):
        sums[c] += p
    g = len(sums)
    return sum(x * x for x in sums.values()) * g / (g - 1) if g > 1 else 0.0


def contrast(rows: list[Row], has: Callable[[Row], bool | None], value: Callable[[Row], float]) -> dict[str, Any]:
    """Mean R with the factor minus without it, two-way clustered (day, stock), from the difference's influence."""
    known = [(t, f) for t in rows for f in [has(t)] if f is not None]
    yes = [value(t) for t, f in known if f]
    no = [value(t) for t, f in known if not f]
    if len(yes) < 2 or len(no) < 2:
        return {"n_with": len(yes), "n_without": len(no), "diff": None, "se": None, "z": None}
    m1, m0 = statistics.fmean(yes), statistics.fmean(no)
    psi = [(value(t) - m1) / len(yes) if f else -(value(t) - m0) / len(no) for t, f in known]
    days = [t["day"] for t, _ in known]
    stocks = [t["symbol"] for t, _ in known]
    cells = [f"{t['day']}|{t['symbol']}" for t, _ in known]
    v_day, v_stock = _cluster_var(psi, days), _cluster_var(psi, stocks)
    se = max(v_day + v_stock - _cluster_var(psi, cells), v_day, v_stock) ** 0.5
    return {"n_with": len(yes), "n_without": len(no), "mean_with": round(m1, 4), "mean_without": round(m0, 4),
            "diff": round(m1 - m0, 4), "se": round(se, 4), "z": round((m1 - m0) / se, 2) if se else None}


def mean_se(rows: list[Row], value: Callable[[Row], float]) -> dict[str, Any]:
    vals = [value(t) for t in rows]
    if not vals:
        return {"n": 0}
    return {"n": len(vals), "mean": round(statistics.fmean(vals), 4),
            "se": round(two_way_se(vals, [t["day"] for t in rows], [t["symbol"] for t in rows]), 4)}


def shape(trades: list[Row], n_days: int, value: Callable[[Row], float], exit_name: str) -> dict[str, Any]:
    """What a profile is like to trade: how often, how often it loses, its swings, its worst run."""
    if not trades:
        return {"n": 0}
    vals = [value(t) for t in trades]
    cum = peak = drawdown = 0.0
    streak = worst_streak = 0
    for t in sorted(trades, key=lambda t: (t[f"exit_ts[{exit_name}]"], t["entry_ts"])):
        cum += value(t)
        peak = max(peak, cum)
        drawdown = min(drawdown, cum - peak)
        streak = streak + 1 if value(t) < 0 else 0
        worst_streak = max(worst_streak, streak)
    by_day: dict[int, float] = defaultdict(float)
    for t in trades:
        by_day[t["day"]] += value(t)
    gains, losses = sum(v for v in vals if v > 0), -sum(v for v in vals if v < 0)
    return {**mean_se(trades, value), "per_day": round(len(vals) / n_days, 2), "days_traded": len(by_day),
            "sd": round(statistics.stdev(vals), 3) if len(vals) > 1 else 0.0,
            "losing_share": round(sum(1 for v in vals if v < 0) / len(vals), 3),
            "full_stop_share": round(sum(1 for t in trades if t[f"r[{exit_name}]"] <= -0.999) / len(vals), 3),
            "target_share": round(sum(1 for t in trades if t[f"r[{exit_name}]"] >= EXITS[exit_name][0] - 1e-9)
                                  / len(vals), 3),
            "max_drawdown_r": round(drawdown, 2), "worst_losing_streak": worst_streak,
            "worst_day_r": round(min(by_day.values()), 2), "total_r": round(sum(vals), 1),
            "profit_factor": round(gains / losses, 2) if losses else None}


# ------------------------------------------------------------------ profiles

PROFILES: dict[str, dict[str, Any]] = {
    "careful": {"tiers": ("critical",), "max_trades": 2, "day_stop_r": -2.0, "prefer": "fewest losers"},
    "tested": {"tiers": ("critical", "high"), "max_trades": None, "day_stop_r": None, "prefer": None},
    "bold": {"tiers": ("critical", "high", "medium"), "max_trades": 6, "day_stop_r": -3.0, "prefer": "largest target"},
    # added after the first run, see the module docstring
    "bold_cost_positive": {"tiers": ("critical", "high"), "max_trades": 6, "day_stop_r": -3.0,
                           "prefer": "largest target"},
}


def admitted(rows: list[Row], profile: str, inst: str) -> list[Row]:
    return [t for t in rows if t["grade"] == "A" and t[f"tier[{inst}]"] in PROFILES[profile]["tiers"]]


def choose_exit(by_sample: dict[str, list[Row]], profile: str) -> tuple[str, dict[str, Any]]:
    """The profile's exit under the fixed rule, and the paired comparisons it was chosen on."""
    prefer = PROFILES[profile]["prefer"]
    paired: dict[str, Any] = {}
    for name in EXITS:
        paired[name] = {s: mean_se(by_sample.get(s, []), lambda t, n=name: t[f"r[{n}]"] - t[f"r[{TESTED_EXIT}]"])
                        for s in HELD_OUT}
    passing = [n for n in EXITS if all(paired[n][s].get("mean", -1) >= -EDGE_MARGIN_R for s in HELD_OUT)]
    if prefer is None or not passing:
        return TESTED_EXIT, paired
    if prefer == "fewest losers":
        ho = by_sample.get("ho", [])
        return min(passing, key=lambda n: (sum(1 for t in ho if t[f"r[{n}]"] < 0), n != TESTED_EXIT)), paired
    return max(passing, key=lambda n: (EXITS[n][0], not EXITS[n][1], n == TESTED_EXIT)), paired


def take(rows: list[Row], profile: str, value: Callable[[Row], float], exit_name: str) -> list[Row]:
    """The trades a profile takes, in order, under its caps: so many a day, none after the day's stop."""
    cap, stop = PROFILES[profile]["max_trades"], PROFILES[profile]["day_stop_r"]
    by_day: dict[int, list[Row]] = defaultdict(list)
    for t in sorted(rows, key=lambda t: t["entry_ts"]):
        by_day[t["day"]].append(t)
    taken: list[Row] = []
    for day_rows in by_day.values():
        mine: list[Row] = []
        for t in day_rows:
            if cap is not None and len(mine) >= cap:
                break
            closed = sum(value(x) for x in mine if x[f"exit_ts[{exit_name}]"] <= t["entry_ts"])
            if stop is not None and closed <= stop:
                break
            mine.append(t)
        taken += mine
    return taken


# ------------------------------------------------------------------ main

def study(samples: dict[str, list[Row]], n_days: dict[str, int]) -> dict[str, Any]:
    grade_a = {s: [t for t in rows if t["grade"] == "A"] for s, rows in samples.items()}
    held = [t for s in HELD_OUT for t in grade_a.get(s, [])]
    z_select = round(statistics.NormalDist().inv_cdf(1 - 0.025 / len(CONTRASTS)), 3)
    result: dict[str, Any] = {"z_select": z_select, "n": {s: len(v) for s, v in grade_a.items()}, "days": n_days}
    gross: Callable[[Row], float] = lambda t: t["r"]  # noqa: E731
    contrasts: dict[str, Any] = {}
    for name, (text, has) in CONTRASTS.items():
        per = {s: contrast(grade_a[s], has, gross) for s in grade_a}
        per["held_out"] = contrast(held, has, gross)
        per["held_out_net_futures"] = contrast(held, has, lambda t: t["r"] - t["cost[futures]"])
        ho, oh = per.get("ho", {}), per.get("oh", {})
        selected = (ho.get("z") is not None and abs(ho["z"]) >= z_select and oh.get("z") is not None
                    and oh["z"] * (1 if ho["z"] > 0 else -1) >= 1.645)
        contrasts[name] = {"compares": text, **per, "verdict": "used" if selected else "context"}
    result["contrasts"] = contrasts
    result["describe"] = {
        key: {s: {label: mean_se([t for t in rows if t.get(key) is not None and lo <= t[key] < hi], gross)
                  for label, lo, hi in buckets} for s, rows in grade_a.items()}
        for key, buckets in DESCRIBE.items()}
    result["describe"]["sector"] = {s: {sec: mean_se([t for t in rows if t["sector"] == sec], gross)
                                        for sec in sorted({t["sector"] for t in rows})} for s, rows in grade_a.items()}
    result["exits"] = {s: {name: {**mean_se(rows, lambda t, n=name: t[f"r[{n}]"]),
                                  "losing_share": round(sum(1 for t in rows if t[f"r[{name}]"] < 0) / len(rows), 3),
                                  "sd": round(statistics.stdev([t[f"r[{name}]"] for t in rows]), 3),
                                  "paired_vs_2R": mean_se(rows, lambda t, n=name: t[f"r[{n}]"] - t["r[2R]"])}
                           for name in EXITS} for s, rows in grade_a.items() if len(rows) > 1}
    result["check_2R_matches_export"] = sum(1 for t in held if abs(t["r[2R]"] - t["r"]) > 1e-6)
    result["liquid_threshold_cr"] = {s: round(statistics.median(known), 1) for s, rows in grade_a.items()
                                     for known in [[t["turnover_cr"] for t in rows if t["turnover_cr"] is not None]]
                                     if known}
    profiles: dict[str, Any] = {}
    for inst in INSTRUMENTS:
        net: Callable[[Row], float] = lambda t, i=inst: t[f"r[{t['_exit']}]"] - t[f"cost[{i}]"]  # noqa: E731
        profiles[inst] = {}
        for p in PROFILES:
            own = {s: admitted(rows, p, inst) for s, rows in grade_a.items()}
            exit_name, paired = choose_exit(own, p)
            per: dict[str, Any] = {"exit": exit_name, "exit_comparisons": paired}
            for s in [*grade_a, "held_out"]:
                rows = own[s] if s != "held_out" else [t for h in HELD_OUT for t in own[h]]
                days = n_days[s] if s != "held_out" else sum(n_days[h] for h in HELD_OUT)
                rows = [{**t, "_exit": exit_name} for t in rows]
                trades = take(rows, p, net, exit_name)
                per[s] = {"net": shape(trades, days, net, exit_name),
                          "gross": mean_se(trades, lambda t: t[f"r[{t['_exit']}]"]),
                          "before_caps": len(rows)}
            profiles[inst][p] = per
    result["profiles"] = profiles
    grade_b = [t for s in HELD_OUT for t in samples.get(s, []) if t["grade"] == "B" and t["alert_min"] < 925]
    result["grade_b_before_square_off"] = {"gross": mean_se(grade_b, gross),
                                           **{inst: mean_se(grade_b, lambda t, i=inst: t["r"] - t[f"cost[{i}]"])
                                              for inst in INSTRUMENTS}}
    return result


def load_sample(export: Path, bar_dir: Path, nifty_csv: Path, vix: Vix) -> tuple[list[Row], int]:
    touches = [t for t in json.loads(export.read_text()) if t["grade"] in ("A", "B")]
    nifty = Nifty(nifty_csv)
    trading = set(nifty.trading)
    years = {int(d[:4]) for d in trading}
    monthly = {monthly_expiry(y, m, trading) for y in range(min(years), max(years) + 1) for m in range(1, 13)}
    by_symbol: dict[str, list[Row]] = defaultdict(list)
    for t in touches:
        by_symbol[t["symbol"]].append(t)
    rows: list[Row] = []
    for symbol, mine in sorted(by_symbol.items()):
        rows += annotate_symbol(mine, read_minutes(bar_dir / f"{symbol}.csv"), nifty, vix, trading, monthly)
    add_sample_flags(rows)
    add_costs(rows)
    first, last = min(day_text(t["entry_ts"]) for t in rows), max(day_text(t["entry_ts"]) for t in rows)
    return rows, sum(1 for d in trading if first <= d <= last)


def main(argv: list[str] | None = None) -> dict[str, Any]:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--exports", type=Path, required=True)
    ap.add_argument("--bars", action="append", required=True, help="SAMPLE=DIR")
    ap.add_argument("--nifty", action="append", required=True, help="SAMPLE=CSV")
    ap.add_argument("--vix", type=Path)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    bars, nifty = dict(i.split("=", 1) for i in args.bars), dict(i.split("=", 1) for i in args.nifty)
    vix = Vix(args.vix)
    samples, n_days = {}, {}
    for s in SAMPLES:
        if s in bars:
            samples[s], n_days[s] = load_sample(args.exports / f"{s}_live_fixed.json", Path(bars[s]),
                                                Path(nifty[s]), vix)
    result = study(samples, n_days)
    if args.out:
        args.out.write_text(json.dumps(result, indent=1))
    print(json.dumps({k: result[k] for k in ("z_select", "n", "days", "check_2R_matches_export")}))
    for name, c in result["contrasts"].items():
        print(f"{name:15} {c['verdict']:8} ho {c.get('ho', {}).get('diff')} z {c.get('ho', {}).get('z')} | "
              f"oh {c.get('oh', {}).get('diff')} z {c.get('oh', {}).get('z')}")
    return result


if __name__ == "__main__":
    main()
