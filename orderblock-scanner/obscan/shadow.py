"""The shadow bucket: paper experiments kept apart from the Signals tab's registered forward test, and never counted
with it.

Two NIFTY options experiments are set up (28 Dec 2026). Their exact rules are to come from the research thread:

``wing_ratio`` the expiry-day wing ratio: on NIFTY's expiry day, between 13:00 and 14:50.
``iron_fly``   the expiry-eve iron fly: at 15:20 on the session before NIFTY's expiry.

Until an experiment's rules are written here (``Experiment.rules``), it trades nothing. The tab shows its next window
and says its rules are pending. Once it has rules, its paper trades go to their own file (``shadow.jsonl``). Each
trade carries the bucket "shadow" and the fingerprint of the experiment's rules, and is summed in its own tally.
Nothing here reads or writes the registered record (``trades.jsonl``). The registered tally reads only rows whose rule
is one of its own, so a shadow row could not be counted there even if it were in that file."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .calendar import nifty_expiry, session_before
from .timeutil import day_start_utc, ist_day

log = logging.getLogger(__name__)

SHADOW_FILE = "shadow.jsonl"
BUCKET = "shadow"


@dataclass(frozen=True, slots=True)
class Experiment:
    key: str
    name: str
    instrument: str
    plain: str
    sessions_before: int    # 0: on the expiry day; 1: on the session before it
    start_min: int          # the window's first minute (Indian time)
    end_min: int            # and its last (the same minute for a single moment)
    rules: str = ""         # the exact rules once the research thread sends them; "" while they are pending

    @property
    def pending(self) -> bool:
        return not self.rules

    def fingerprint(self) -> str:
        """The experiment as set, in 12 hex digits: a change to its rules or its window changes it."""
        spec = {"key": self.key, "instrument": self.instrument, "sessions_before": self.sessions_before,
                "window": [self.start_min, self.end_min], "rules": self.rules}
        return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


EXPERIMENTS: dict[str, Experiment] = {e.key: e for e in (
    Experiment("wing_ratio", "Expiry-day wing ratio", "NIFTY options, the expiring week",
               "A ratio position in NIFTY's wings (strikes away from the price), on the expiry day.",
               0, 13 * 60, 14 * 60 + 50),
    Experiment("iron_fly", "Expiry-eve iron fly", "NIFTY options, the next day's expiry",
               "An iron fly on NIFTY (the at-the-money call and put sold, a call and a put further out bought), "
               "opened the session before the expiry.", 1, 15 * 60 + 20, 15 * 60 + 20),
)}


def next_window(exp: Experiment, now: int) -> tuple[int, int, int]:
    """The experiment's window that has not yet ended at ``now``: its start, its end (exclusive) and the NIFTY
    expiry it is for. Expiries follow the Tuesday schedule, moved to the session before a fixed-date holiday."""
    expiry = nifty_expiry(ist_day(now))
    while True:
        day = expiry
        for _ in range(exp.sessions_before):
            day = session_before(day)
        start = day_start_utc(day) + exp.start_min * 60
        end = day_start_utc(day) + (exp.end_min + 1) * 60
        if end > now:
            return start, end, expiry
        expiry = nifty_expiry(expiry + 1)


class ShadowBook:
    """The shadow bucket's finished paper trades, in their own file beside the registered record."""

    def __init__(self, folder: Path | None) -> None:
        self.folder = folder  # strategies/ beside the settings; None keeps nothing (tests)
        self.records: list[dict[str, Any]] = []

    def load(self) -> None:
        if self.folder is not None:
            self.records = list(read_shadow(self.folder / SHADOW_FILE))

    def add(self, row: dict[str, Any]) -> dict[str, Any]:
        """Keep a finished shadow paper trade, under its experiment's rules fingerprint. An experiment whose rules
        are pending cannot have trades."""
        exp = EXPERIMENTS[str(row.get("experiment"))]
        if exp.pending:
            raise ValueError(f"{exp.key} has no rules yet: nothing is traded under it")
        stored = {**row, "bucket": BUCKET, "rules_fingerprint": exp.fingerprint()}
        self.records.append(stored)
        if self.folder is not None:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                with open(self.folder / SHADOW_FILE, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(stored, separators=(",", ":")) + "\n")
            except OSError:
                log.exception("could not save a shadow paper trade")
        return stored


def read_shadow(path: Path) -> Iterable[dict[str, Any]]:
    """The shadow bucket's rows in ``path``; anything else in it is skipped."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("bucket") == BUCKET and row.get("experiment") in EXPERIMENTS:
            yield row
