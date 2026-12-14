"""Each plan alert and what became of it, joined into one trade record.

A plan alert leaves up to five journal rows: ``alert`` (the plan, its tier and costs, the option quote it
carried), ``option_entry`` (the quote moments later), ``outcome`` (the stock's result), ``option_outcome`` (the
option's) and ``control`` (the same trade at the same minute on past sessions, ``obscan.control``). ``join``
puts them together by stock and alert time.

A day's journal holds every alert of every tier - two to four megabytes on a busy day - so nothing here
parses it more than once:

* ``DayLog`` keeps today's plan rows in memory, fed by the runtime as they are written (and read back from
  today's file once at start-up, after a restart). The Board reads it.
* ``TradeIndex`` joins each finished day once and keeps the result in ``journal/research/DAY.json``, rebuilt
  only when that day's file changes. The Research tab reads it, with today's trades from the ``DayLog``.

Read-only for the alert path: nothing here is imported by the modules that make an alert.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .journal import FILE_MODE, Journal, day_name
from .timeutil import ist_day

log = logging.getLogger(__name__)
KINDS = ("alert", "option_entry", "outcome", "option_outcome", "control")
INDEX_VERSION = 1
INDEX_FOLDER = "research"
# Substrings a line must hold to be worth parsing (rows are written compactly, so these are exact). A quote
# inside a string value is escaped in JSON, so alert text cannot fake them.
_MARKERS = ('"plan":"', '"kind":"option_entry"', '"kind":"outcome"', '"kind":"option_outcome"', '"kind":"control"')
OPTION_KEYS = ("key", "label", "kind", "strike", "expiry", "expiry_ts", "expiry_today", "lot", "bid", "ask", "mid",
               "spread_pct", "liquidity", "liquidity_why", "iv", "cost_r", "ev_r", "risk_lot", "delta", "gamma_1pct",
               "theta_day", "vega_lot", "moneyness", "practice", "at_entry", "at_stop", "at_target")
OUTCOME_KEYS = ("exit_ts", "exit_price", "r", "outcome", "mfe_r", "mae_r", "mfe_ts", "held_min")
ENTRY_KEYS = ("bid", "ask", "ltp", "spread", "at", "iv")
RESULT_KEYS = ("entry_ask", "entry_spread", "entry_at", "entry_iv", "exit_bid", "exit_spread", "exit_iv", "charges",
               "pnl_lot", "risk_lot", "r", "error", "lot")


def _key(row: dict[str, Any], ts_field: str = "alert_ts") -> tuple[str, int]:
    return str(row.get("symbol", "")), int(row[ts_field])


def _pick(row: dict[str, Any] | None, keys: Iterable[str]) -> dict[str, Any] | None:
    return None if row is None else {k: row.get(k) for k in keys}


def trade_record(alert: dict[str, Any], outcome: dict[str, Any] | None = None, entry: dict[str, Any] | None = None,
                 result: dict[str, Any] | None = None, control: dict[str, Any] | None = None) -> dict[str, Any]:
    """One plan alert and the rows that followed it, in the fields the Board and the Research tab use."""
    costs = alert.get("costs") or {}
    rows = costs.get("rows") or {}
    option = alert.get("option") or None
    return {
        "symbol": str(alert["symbol"]), "alert_ts": int(alert["ts"]), "day": day_name(alert["ts"]),
        "grade": alert.get("grade"), "tier": alert.get("tier"), "why": alert.get("why"),
        "direction": alert.get("direction"), "zone_id": alert.get("zone_id"), "tf": alert.get("tf"),
        "entry": alert.get("entry"), "stop": alert.get("stop"), "target": alert.get("target"),
        "risk_bps": alert.get("risk_bps"), "checks": alert.get("checks") or {}, "practice": bool(alert.get("practice")),
        "edge_r": costs.get("edge_r"), "net_r": {k: v.get("net_r") for k, v in rows.items()},
        "cost_r": {k: v.get("cost_r") for k, v in rows.items()}, "impact": alert.get("impact") or [],
        "events": alert.get("events") or [], "option": _pick(option, OPTION_KEYS) if option else None,
        "outcome": _pick(outcome, OUTCOME_KEYS), "entry_quote": _pick(entry, ENTRY_KEYS),
        "option_result": _pick(result, RESULT_KEYS),
        "control": None if control is None else {"n": control.get("n"), "mean_r": control.get("mean_r"),
                                                 "rs": control.get("rs") or [], "days": control.get("days") or []},
    }


def group(rows: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Journal rows by kind (plan alerts only), for ``join``."""
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in KINDS}
    for row in rows:
        kind = row.get("kind")
        if kind in out and (kind != "alert" or row.get("plan")):
            out[str(kind)].append(row)
    return out


def join(rows: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Trade records in alert order, one per plan alert (the later of two rows for the same alert wins)."""
    outcomes = {_key(r): r for r in rows.get("outcome", [])}
    results = {_key(r): r for r in rows.get("option_outcome", [])}
    entries = {_key(r): r for r in rows.get("option_entry", [])}
    controls = {_key(r): r for r in rows.get("control", [])}
    alerts = {_key(a, "ts"): a for a in rows.get("alert", [])}
    return [trade_record(a, outcomes.get(k), entries.get(k), results.get(k), controls.get(k))
            for k, a in sorted(alerts.items(), key=lambda kv: (kv[0][1], kv[0][0]))]


def read_trade_rows(path: Path) -> list[dict[str, Any]]:
    """The rows of one journal file that belong to plan trades, parsing only the lines that can."""
    if not path.is_file():
        return []
    out = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if not any(m in line for m in _MARKERS):
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a line cut short by a crash
            kind = row.get("kind")
            if kind in KINDS and (kind != "alert" or row.get("plan")):
                out.append(row)
    return out


class DayLog:
    """Today's plan rows, in memory. A row of a later day starts a new log; rows of earlier days are ignored."""

    def __init__(self) -> None:
        self.day = -1
        self.rows: dict[str, list[dict[str, Any]]] = {k: [] for k in KINDS}

    def add(self, kind: str, row: dict[str, Any]) -> None:
        if kind not in self.rows or (kind == "alert" and not row.get("plan")):
            return
        day = ist_day(int(row["ts"] if kind == "alert" else row["alert_ts"]))
        if day > self.day:
            self.day = day
            self.rows = {k: [] for k in KINDS}
        if day == self.day:
            self.rows[kind] = [*self.rows[kind], row]

    def load(self, rows: Iterable[dict[str, Any]]) -> None:
        for row in rows:
            self.add(str(row.get("kind")), row)

    def trades(self) -> list[dict[str, Any]]:
        return join(self.rows)


class TradeIndex:
    """Joined trades of every finished journal day, each day parsed once and kept beside the journal."""

    def __init__(self, journal: Journal) -> None:
        self.journal = journal
        self.folder = journal.folder / INDEX_FOLDER
        self._cache: dict[str, tuple[tuple[int, int], list[dict[str, Any]]]] = {}
        self._lock = threading.Lock()  # the app and the Telegram bot can both ask at once, each from a thread

    def trades(self, before_day: str) -> list[dict[str, Any]]:
        """Every day before ``before_day`` (YYYY-MM-DD). Run it off the event loop: a first build reads files."""
        with self._lock:
            kept = self.journal.days()
            out: list[dict[str, Any]] = []
            for day in (d for d in kept if d < before_day):
                out.extend(self._day(day))
            self._forget(set(kept))
            return out

    def _day(self, day: str) -> list[dict[str, Any]]:
        src = self.journal.folder / f"{day}.jsonl"
        try:
            st = src.stat()
        except OSError:
            return []
        sig = (st.st_size, st.st_mtime_ns)
        hit = self._cache.get(day)
        if hit is not None and hit[0] == sig:
            return hit[1]
        trades = self._load(day, sig)
        if trades is None:
            trades = join(group(read_trade_rows(src)))
            self._save(day, sig, trades)
        self._cache[day] = (sig, trades)
        return trades

    def _load(self, day: str, sig: tuple[int, int]) -> list[dict[str, Any]] | None:
        path = self.folder / f"{day}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if data.get("v") != INDEX_VERSION or [data.get("size"), data.get("mtime_ns")] != list(sig):
            return None
        trades = data.get("trades")
        return trades if isinstance(trades, list) else None

    def _save(self, day: str, sig: tuple[int, int], trades: list[dict[str, Any]]) -> None:
        body = json.dumps({"v": INDEX_VERSION, "size": sig[0], "mtime_ns": sig[1], "trades": trades},
                          separators=(",", ":"), default=str)
        tmp = self.folder / f".{day}.json.tmp"
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(body)
            os.replace(tmp, self.folder / f"{day}.json")
        except OSError:  # a full disk costs a re-parse next time, nothing more
            log.exception("research index write failed")

    def _forget(self, days: set[str]) -> None:
        """Drop the index of days the journal no longer keeps (it prunes after a year)."""
        for day in [d for d in self._cache if d not in days]:
            del self._cache[day]
        if not self.folder.is_dir():
            return
        for path in self.folder.glob("*.json"):
            if path.stem not in days:
                path.unlink(missing_ok=True)
