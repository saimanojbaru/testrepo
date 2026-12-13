"""A daily record of what the app said and what happened next, kept on the device.

Each day is one JSON-lines file, ``journal/YYYY-MM-DD.jsonl``, readable only by this user:

* ``session`` - the scanner started (feed, symbols, version);
* ``alert``   - every alert, with its tier, the reason, and the plan's numbers when it had one;
* ``route``   - for each notification channel, whether it was sent and why not;
* ``outcome`` - what a plan alert went on to do: target, stop, or the price when it timed out;
* ``settings``- which settings changed (names only, never values of secrets).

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
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .evaluate import EvalConfig, clustered_se
from .models import Bar
from .timeutil import IST_OFFSET_SEC, ist_day, session_close_ts

log = logging.getLogger(__name__)
FILE_MODE = 0o600
KEEP_DAYS = 365


def day_name(ts: float) -> str:
    return datetime.fromtimestamp(int(ts) + IST_OFFSET_SEC, UTC).strftime("%Y-%m-%d")


class Journal:
    def __init__(self, folder: Path | str, keep_days: int = KEEP_DAYS) -> None:
        self.folder = Path(folder)
        self.keep_days = keep_days
        self._pruned = False

    def write(self, kind: str, ts: float, data: dict[str, Any] | None = None, **extra: Any) -> None:
        row = {**(data or {}), **extra, "kind": kind, "ts": int(ts)}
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


class PlanTracker:
    """Follows every plan alert to its outcome on the live 1-minute bars."""

    def __init__(self, journal: Journal | None = None, cfg: EvalConfig | None = None,
                 close_min: int = 15 * 60 + 30) -> None:
        self.journal = journal
        self.cfg = cfg or EvalConfig()
        self.close_min = close_min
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
        target = alert.get("target")
        if target is None:  # the card showed no target: measure the backtest's fixed 2R
            target = entry + self.cfg.rr * risk if bull else entry - self.cfg.rr * risk
        ts = int(alert["ts"])
        last_exit = session_close_ts(ts, self.close_min) - self.cfg.exit_before_close_min * 60
        deadline = min(ts + self.cfg.max_hold_min * 60, last_exit)
        self.open[str(alert["symbol"])].append(_Open(alert, bull, entry, stop, float(target), risk, deadline))

    def on_bar(self, bar: Bar) -> list[dict[str, Any]]:
        if bar.tf != 1 or bar.symbol not in self.open:
            return []
        done, still = [], []
        for p in self.open[bar.symbol]:
            if bar.start < int(p.alert["ts"]):
                still.append(p)
                continue
            result = self._step(p, bar)
            (done if result else still).append(result or p)
        if still:
            self.open[bar.symbol] = still
        else:
            del self.open[bar.symbol]
        for row in done:
            self.results.append(row)
            if self.journal is not None:
                self.journal.write("outcome", row["exit_ts"], row)
        return done

    def _step(self, p: _Open, bar: Bar) -> dict[str, Any] | None:
        if ist_day(bar.start) != ist_day(int(p.alert["ts"])):
            return self._close(p, bar.start, None, "timeout")  # the data skipped to the next day
        stop_hit = bar.low <= p.stop if p.bull else bar.high >= p.stop
        target_hit = bar.high >= p.target if p.bull else bar.low <= p.target
        if stop_hit:
            return self._close(p, bar.end, -1.0, "loss")
        if target_hit:
            return self._close(p, bar.end, abs(p.target - p.entry) / p.risk, "win")
        if bar.end >= p.deadline:
            move = bar.close - p.entry if p.bull else p.entry - bar.close
            return self._close(p, bar.end, move / p.risk, "timeout")
        return None

    def _close(self, p: _Open, ts: int, r: float | None, outcome: str) -> dict[str, Any]:
        a = p.alert
        return {"alert_ts": int(a["ts"]), "exit_ts": ts, "symbol": a["symbol"], "direction": a["direction"],
                "grade": a.get("grade"), "tier": a.get("tier"), "entry": p.entry, "stop": p.stop,
                "target": p.target, "r": None if r is None else round(r, 3), "outcome": outcome}

    def pending(self) -> int:
        return sum(len(v) for v in self.open.values())


def record(outcomes: list[dict[str, Any]], cost_bps: float = 0.0) -> dict[str, Any]:
    """Live results by grade: count, win rate, mean R and its day-clustered standard error."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in outcomes:
        if row.get("r") is None:
            continue
        groups[str(row.get("grade") or "?")].append(row)
        groups["all"].append(row)
    out = {}
    for grade, rows in sorted(groups.items()):
        rs = [r["r"] - cost_bps / 1e4 * r["entry"] / abs(r["entry"] - r["stop"]) for r in rows]
        days = [ist_day(r["alert_ts"]) for r in rows]
        n = len(rs)
        out[grade] = {"n": n, "days": len(set(days)), "win": sum(1 for r in rows if r["outcome"] == "win") / n,
                      "avg_r": round(sum(rs) / n, 3), "se": round(clustered_se(rs, days), 3)}
    return out


def record_text(rec: dict[str, Any]) -> str:
    if not rec:
        return "No plan alert has finished yet. The record fills in as the app runs during market hours."
    lines = ["Live record of plan alerts (entry at the alert bar's close, before costs):"]
    for grade in ("A", "B", "C", "?", "all"):
        g = rec.get(grade)
        if g:
            label = "All" if grade == "all" else f"Grade {grade}"
            lines.append(f"{label}: n={g['n']} over {g['days']} day(s), win {g['win'] * 100:.0f}%, "
                         f"avg {g['avg_r']:+.2f}R ±{g['se']:.2f}")
    if rec["all"]["n"] < 30:
        lines.append("Too few trades to judge yet: wait for 30+ before trusting the average.")
    return "\n".join(lines)
