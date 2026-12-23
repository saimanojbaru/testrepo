"""A daily record of what the app said and what happened next, kept on the device.

Each day is one JSON-lines file, ``journal/YYYY-MM-DD.jsonl``, readable only by this user:

* ``session``        - the scanner started: feed, symbols, configuration hash, index-weights version;
* ``alert``          - every alert: tier and reason, each channel's send/hold decision, and for a plan
  the levels, the grade's checks, the cost estimate per instrument and the priced option;
* ``option_entry``   - the option's quote moments after a plan alert (what an order would have paid);
* ``outcome``        - what a plan went on to do on the stock: target, stop, or the price at time-out;
* ``option_outcome`` - what the option did over the same trade: bid at the exit, spread, charges, R;
* ``digest``         - a pushed summary of alerts held back by a cooldown or a cap;
* ``settings``       - which settings changed (names only, never values of secrets).

Every row carries ``v`` (this layout's version) and ``app`` (the app version that wrote it).

``PlanTracker`` resolves plan alerts live from the 1-minute bars, with the backtest's rules
(entry at the alert bar's close, the next bars decide, a bar that hits both stop and target is
a loss, exit after ``max_hold_min`` or five minutes before the close). So the app keeps a
forward test of itself; ``record`` summarises it by grade.
"""

from __future__ import annotations

import json
import logging
import os
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .evaluate import EvalConfig, clustered_se
from .models import Bar
from .timeutil import IST_OFFSET_SEC, ist_day, session_close_ts

log = logging.getLogger(__name__)
FILE_MODE = 0o600
KEEP_DAYS = 365
MIN_DAYS_FOR_MARGIN = 2  # a day-clustered standard error needs at least two days (evaluate.clustered_se)
SCHEMA_VERSION = 2


def day_name(ts: float) -> str:
    return datetime.fromtimestamp(int(ts) + IST_OFFSET_SEC, UTC).strftime("%Y-%m-%d")


class Journal:
    def __init__(self, folder: Path | str, keep_days: int = KEEP_DAYS) -> None:
        self.folder = Path(folder)
        self.keep_days = keep_days
        self._pruned = False

    def write(self, kind: str, ts: float, data: dict[str, Any] | None = None, **extra: Any) -> None:
        from . import __version__

        row = {**(data or {}), **extra, "kind": kind, "ts": int(ts), "v": SCHEMA_VERSION, "app": __version__}
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / f"{day_name(ts)}.jsonl"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, FILE_MODE)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, separators=(",", ":"), default=str) + "\n")
            if not self._pruned:
                self._pruned = True
                self.prune(ts)
        except OSError:  # a full disk must not stop the scanner
            log.exception("journal write failed")

    def days(self) -> list[str]:
        if not self.folder.is_dir():
            return []
        return sorted(p.stem for p in self.folder.glob("*.jsonl"))

    def read(self, day: str) -> list[dict[str, Any]]:
        path = self.folder / f"{day}.jsonl"
        if len(day) != 10 or not path.is_file():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue  # a line cut short by a crash
        return rows

    def rows(self, kind: str) -> list[dict[str, Any]]:
        return [r for day in self.days() for r in self.read(day) if r.get("kind") == kind]

    def prune(self, now: float) -> None:
        cutoff = day_name(now - self.keep_days * 86400)
        for day in self.days():
            if day < cutoff:
                (self.folder / f"{day}.jsonl").unlink(missing_ok=True)


def changed_keys(update: dict[str, Any], prefix: str = "") -> list[str]:
    """Names of the settings an update touches; secret values are never written."""
    keys = []
    for key, value in update.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            keys.extend(changed_keys(value, f"{name}."))
        else:
            keys.append(name)
    return sorted(keys)


@dataclass
class _Open:
    alert: dict[str, Any]
    bull: bool
    entry: float
    stop: float
    target: float
    risk: float
    deadline: int
    best: float = 0.0          # the furthest the stock went the plan's way, in R (the entry is 0)
    worst: float = 0.0         # and against it
    best_ts: int | None = None
    break_even_at: float | None = None  # a profile's exit: the price that moves the stop to the entry
    armed: bool = False                 # the stop is at the entry (from the minute after that price traded)


class PlanTracker:
    """Follows every plan alert to its outcome on the live 1-minute bars."""

    def __init__(self, journal: Journal | None = None, cfg: EvalConfig | None = None,
                 close_min: int = 15 * 60 + 30, break_even_r: float | None = None) -> None:
        self.journal = journal
        self.cfg = cfg or EvalConfig()
        self.close_min = close_min
        # A risk profile's exit (obscan.profiles), never the forward test's: once the trade is this many R up the
        # stop moves to the entry, from the next minute (whether it moved before a dip in the same minute is unknown).
        self.break_even_r = break_even_r
        self.open: dict[str, list[_Open]] = defaultdict(list)
        self.results: list[dict[str, Any]] = []

    def watch(self, alert: dict[str, Any]) -> None:
        entry, stop = alert.get("entry"), alert.get("stop")
        if entry is None or stop is None:
            return
        bull = alert.get("direction") == "bull"
        risk = entry - stop if bull else stop - entry
        if risk <= 0:
            return
        # The exit the backtest measured, whatever level the card also showed: the forward test checks
        # the tested plan (amendment 1 of the protocol).
        target = entry + self.cfg.rr * risk if bull else entry - self.cfg.rr * risk
        ts = int(alert["ts"])
        last_exit = session_close_ts(ts, self.close_min) - self.cfg.exit_before_close_min * 60
        deadline = min(ts + self.cfg.max_hold_min * 60, last_exit)
        be = None if self.break_even_r is None else entry + (risk if bull else -risk) * self.break_even_r
        self.open[str(alert["symbol"])].append(_Open(alert, bull, entry, stop, float(target), risk, deadline,
                                                     break_even_at=be))

    def on_bar(self, bar: Bar) -> list[dict[str, Any]]:
        if bar.tf != 1 or bar.symbol not in self.open:
            return []
        done, still = [], []
        for p in self.open[bar.symbol]:
            if bar.start < int(p.alert["ts"]):
                still.append(p)
                continue
            seen, result = self._step(p, bar)
            (done if result else still).append(result or seen)
        if still:
            self.open[bar.symbol] = still
        else:
            del self.open[bar.symbol]
        return self._record(done)

    def expire(self, now: int, last_price: Callable[[str], float | None]) -> list[dict[str, Any]]:
        """Close plans whose deadline passed before ``now`` without the bar that ends there (a quiet or
        halted stock sends none): flat by the clock at the last price seen. So no plan, and no option leg on
        one, is held into the close, where a stock option in the money settles by delivery (F-80)."""
        done = []
        for symbol in [s for s, plans in self.open.items() if any(p.deadline <= now for p in plans)]:
            price = last_price(symbol)
            for p in self.open[symbol]:
                if p.deadline > now:
                    continue
                move = None if price is None else (price - p.entry if p.bull else p.entry - price)
                done.append(self._close(p, p.deadline, None if move is None else move / p.risk, "timeout", price))
            still = [p for p in self.open[symbol] if p.deadline > now]
            if still:
                self.open[symbol] = still
            else:
                del self.open[symbol]
        return self._record(done)

    def _record(self, done: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for row in done:
            self.results.append(row)
            if self.journal is not None:
                self.journal.write("outcome", row["exit_ts"], row)
        return done

    def _step(self, p: _Open, bar: Bar) -> tuple[_Open, dict[str, Any] | None]:
        """The plan after one more bar, and its result if that bar ended it. The furthest move either way is
        kept for the Research tab (``mfe_r``, ``mae_r``); it never changes the result."""
        if ist_day(bar.start) != ist_day(int(p.alert["ts"])):
            return p, self._close(p, bar.start, None, "timeout")  # the data skipped to the next day
        stop_hit = bar.low <= p.stop if p.bull else bar.high >= p.stop
        target_hit = bar.high >= p.target if p.bull else bar.low <= p.target
        best = (bar.high - p.entry if p.bull else p.entry - bar.low) / p.risk
        worst = (bar.low - p.entry if p.bull else p.entry - bar.high) / p.risk
        if stop_hit:
            # The bar's best is not counted: whether it came before the stop inside the minute is unknown.
            if p.armed:
                seen = _seen(p, None, min(worst, 0.0), bar.end)
                return seen, self._close(seen, bar.end, 0.0, "breakeven", p.stop)
            seen = _seen(p, None, -1.0, bar.end)
            return seen, self._close(seen, bar.end, -1.0, "loss", p.stop)
        target_r = abs(p.target - p.entry) / p.risk
        if target_hit:
            seen = _seen(p, target_r, worst, bar.end)
            return seen, self._close(seen, bar.end, target_r, "win", p.target)
        seen = _seen(p, best, worst, bar.end)
        if bar.end >= p.deadline:
            move = bar.close - p.entry if p.bull else p.entry - bar.close
            return seen, self._close(seen, bar.end, move / p.risk, "timeout", bar.close)
        if p.break_even_at is not None and not p.armed and (
                bar.high >= p.break_even_at if p.bull else bar.low <= p.break_even_at):
            seen = replace(seen, armed=True, stop=p.entry)
        return seen, None

    def _close(self, p: _Open, ts: int, r: float | None, outcome: str,
               exit_price: float | None = None) -> dict[str, Any]:
        a = p.alert
        return {"alert_ts": int(a["ts"]), "exit_ts": ts, "symbol": a["symbol"], "direction": a["direction"],
                "grade": a.get("grade"), "tier": a.get("tier"), "zone_id": a.get("zone_id"),
                "checks": a.get("checks"), "entry": p.entry, "stop": a["stop"], "target": p.target,
                "exit_price": exit_price, "r": None if r is None else round(r, 3), "outcome": outcome,
                "practice": bool(a.get("practice")), "mfe_r": round(p.best, 3), "mae_r": round(p.worst, 3),
                "mfe_ts": p.best_ts, "held_min": round((ts - int(a["ts"])) / 60)}

    def pending(self) -> int:
        return sum(len(v) for v in self.open.values())

    def open_keys(self) -> set[tuple[str, int]]:
        """(stock, alert time) of every plan still being followed."""
        return {(symbol, int(p.alert["ts"])) for symbol, plans in self.open.items() for p in plans}


def _seen(p: _Open, best: float | None, worst: float, ts: int) -> _Open:
    if best is not None and best > p.best:
        return replace(p, best=best, best_ts=ts, worst=min(p.worst, worst))
    return replace(p, worst=min(p.worst, worst))


def option_result(alert: dict[str, Any], entry: dict[str, Any], exit_bid: float | None,
                  exit_spread: float | None, outcome: dict[str, Any], exit_iv: float | None = None) -> dict[str, Any]:
    """The option trade that mirrors a finished plan: bought at the ask moments after the alert,
    sold at the bid when the stock hit its stop or target or timed out. R is the net result over
    the option risk the card showed at the alert (premium lost at the stop, plus spread and charges).
    The implied volatility at both quotes is kept for the Research tab; it plays no part in R."""
    from .costs import charges

    opt = alert.get("option") or {}
    row: dict[str, Any] = {"alert_ts": int(alert["ts"]), "exit_ts": outcome["exit_ts"], "symbol": alert["symbol"],
                           "grade": alert.get("grade"), "tier": alert.get("tier"), "key": opt.get("key"),
                           "label": opt.get("label"), "lot": opt.get("lot"), "iv": opt.get("iv"),
                           "practice": bool(opt.get("practice") or alert.get("practice")),
                           "stock_r": outcome.get("r"), "stock_outcome": outcome.get("outcome"),
                           "entry_at": entry.get("at"), "entry_iv": entry.get("iv"), "exit_iv": exit_iv}
    ask, lot, risk_lot = entry.get("ask"), opt.get("lot"), opt.get("risk_lot")
    if not ask or exit_bid is None or not lot or not risk_lot:
        row.update({"r": None, "error": "no quote at the entry or the exit"})
        return row
    qty = int(lot)
    fees = charges("options", ask * qty, exit_bid * qty)
    pnl = (exit_bid - ask) * qty - fees
    row.update({"entry_ask": ask, "entry_spread": entry.get("spread"), "exit_bid": exit_bid,
                "exit_spread": exit_spread, "charges": round(fees, 2), "pnl_lot": round(pnl, 2),
                "risk_lot": risk_lot, "r": round(pnl / float(risk_lot), 3)})
    return row


def _group_stats(rows: list[dict[str, Any]], value: Any, day_of: Any, win: Any) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.get("r") is None:
            continue
        groups[str(row.get("grade") or "?")].append(row)
        groups["all"].append(row)
    out = {}
    for grade, members in sorted(groups.items()):
        rs = [value(r) for r in members]
        days = [day_of(r) for r in members]
        n = len(rs)
        out[grade] = {"n": n, "days": len(set(days)), "win": sum(1 for r in members if win(r)) / n,
                      "avg_r": round(sum(rs) / n, 3), "se": round(clustered_se(rs, days), 3)}
    return out


def option_record(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Live option results by grade (``option_outcome`` rows): the trade you would actually have had."""
    return _group_stats(rows, lambda r: r["r"], lambda r: ist_day(r["alert_ts"]), lambda r: r["r"] > 0)


def record(outcomes: list[dict[str, Any]], cost_bps: float = 0.0) -> dict[str, Any]:
    """Live results by grade: count, win rate, mean R and its day-clustered standard error."""
    return _group_stats(outcomes, lambda r: r["r"] - cost_bps / 1e4 * r["entry"] / abs(r["entry"] - r["stop"]),
                        lambda r: ist_day(r["alert_ts"]), lambda r: r["outcome"] == "win")


def margin_text(stats: dict[str, Any]) -> str:
    """The margin of error of a record row. Clustered by day, it cannot be measured from one day of trades: the
    standard error then comes out as zero, which would read as certainty, so it says so instead."""
    if stats.get("days", 0) < MIN_DAYS_FOR_MARGIN:
        return "(margin of error needs trades from 2+ days)"
    return f"±{stats['se']:.2f}"


def option_record_text(rec: dict[str, Any], practice: int = 0) -> str:
    note = f" ({practice} practice result(s) left out)" if practice else ""
    if not rec:
        return f"Option results: none yet{note}. Each plan alert's option is quoted at the alert and at the exit."
    a = rec.get("A")
    head = "Option results (bought at the ask, sold at the bid, after charges)"
    if a is None:
        return f"{head}: no grade-A trade yet{note}."
    return (f"{head}: grade A n={a['n']} over {a['days']} day(s), win {a['win'] * 100:.0f}%, "
            f"avg {a['avg_r']:+.2f}R {margin_text(a)}{note}")


def record_text(rec: dict[str, Any], practice: bool = False) -> str:
    if not rec:
        return "No plan alert has finished yet. The record fills in as the app runs during market hours."
    kind = "Practice record (simulated prices, not evidence)" if practice else "Live record"
    lines = [f"{kind} of plan alerts (entry at the alert bar's close, before costs):"]
    for grade in ("A", "B", "C", "?", "all"):
        g = rec.get(grade)
        if g:
            label = "All" if grade == "all" else f"Grade {grade}"
            lines.append(f"{label}: n={g['n']} over {g['days']} day(s), win {g['win'] * 100:.0f}%, "
                         f"avg {g['avg_r']:+.2f}R {margin_text(g)}")
    if rec["all"]["n"] < 30:
        lines.append("Too few trades to judge yet: wait for 30+ before trusting the average.")
    return "\n".join(lines)
