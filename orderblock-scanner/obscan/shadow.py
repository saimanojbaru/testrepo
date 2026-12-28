"""The shadow bucket: two NIFTY options paper experiments kept apart from the Signals tab's registered forward test,
and never counted with it. Paper only: nothing here places an order.

``eve_condor`` (SHADOW_EVE_CONDOR) and ``wing_ratio`` (SHADOW_WING_RATIO) follow the research thread's rules of
28 Dec 2026, written out word for word in ``CONDOR_RULES``, ``WING_RULES`` and ``COMMON_RULES`` below, with every
number the engine uses in the experiment's ``params``: a change to either changes its fingerprint.

Bars are named by their start, as the brokers' candles are: the 15:19 bar closes at 15:20:00, the 12:00 five-minute
bar at 12:05:00. A decision is made at its bar's close and its fill (t+0) is the quote asked for at that moment, so
the next minute's open; t+60s is about the next minute's close. NIFTY's closes come from the live feed. The option
prices come from the broker's full-quote request (last price, bid, ask and the last trade's time) at each decision,
fill and exit, not from the stream: it is asked off the event loop, so a slow answer cannot hold up the feed.

Finished trades, and eligible days that traded nothing (skipped, with the reason, or missed while the app was not
running), go to their own file (``shadow.jsonl``), each with the bucket "shadow" and the fingerprint of its
experiment's rules. Open positions are kept in ``shadow_open.json`` so a restart does not lose them, and every check
in ``shadow_log.jsonl``. Nothing here reads or writes the registered record (``trades.jsonl``). The registered tally
reads only rows whose rule is one of its own, so a shadow row could not be counted there even if it were in that
file."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .calendar import is_session, nifty_expiry, session_before
from .costs import BROKERAGE_PER_ORDER, charges
from .options import INDEX_LOTS, Contract, OptionDesk, Quote
from .timeutil import day_start_utc, ist_day, ist_seconds_of_day

log = logging.getLogger(__name__)

SHADOW_FILE = "shadow.jsonl"     # finished paper trades, and eligible days that traded nothing
OPEN_FILE = "shadow_open.json"   # open paper positions, kept across restarts
LOG_FILE = "shadow_log.jsonl"    # every check the experiments made
BUCKET = "shadow"
STATE_VERSION = 1

UNDERLYING = "NIFTY"
LOT = INDEX_LOTS[UNDERLYING]
STRIKE_STEP = 50       # K = round(NIFTY / 50) * 50
FRESH_SEC = 3 * 60     # a last trade no more than 3 minutes old
SNAP_AFTER_SEC = 60    # the second look at each fill
LATE_SEC = 30          # a decision or a second look not asked for by then is missed (the app was not running)
RETRY_SEC = 3          # a failed quote request is asked again after this
WARM_MIN = 15          # the contract list is loaded up to this long before a decision, so the decision is not slowed
SLIPPAGE = 0.005       # of the premium, on each fill of each leg
KEEP_DAYS = 3          # decisions remembered this long, so a restart does not make one twice
CHECKS_KEPT = 200      # the latest checks held for the tab

# SHADOW_EVE_CONDOR
CONDOR_ENTRY_MIN = 15 * 60 + 20   # decided at the 15:19 bar's close, which is this moment
CONDOR_EXIT_MIN = 15 * 60 + 20    # the expiry day's close of every leg when NIFTY stayed inside the straddle
WATCH_FROM_MIN = 9 * 60 + 15      # the expiry day's first 1-minute bar
WATCH_TO_MIN = 15 * 60 + 18       # its last bar whose trigger exits before 15:20
SHORT_AWAY, LONG_AWAY = 100, 500
WIDTH = LONG_AWAY - SHORT_AWAY
PAPER_CAPITAL = 1_000_000.0       # Rs 10 lakh
CONDOR_RISK = 0.10                # (400 - credit) x quantity = 10% of the capital

# SHADOW_WING_RATIO
WING_BAR_MIN = 5
WING_FIRST_MIN, WING_LAST_MIN = 12 * 60, 14 * 60 + 50   # the 5-minute bars, by their start
WING_AWAY, TRADE_AWAY = 200, 100
WING_HOURS = ((11 * 60 + 15, -0.0089, 0.5446), (12 * 60 + 15, 0.0098, 0.5687),
              (13 * 60 + 15, 0.0194, 0.5578), (14 * 60 + 15, -0.0056, 0.4913))  # (from, mean, sd), an hour each
Z_CALL, Z_PUT = 1.576, -1.703
HOLD_MIN = 45
CAP_MIN = 15 * 60 + 14
PREMIUM = 25_000.0
MARKET_SHUT_MIN = 15 * 60 + 30    # an exit not priced by then cannot be
RULES_DAY = (date(2026, 12, 28) - date(1970, 1, 1)).days  # the rules came that afternoon: none missed is recorded

COMMON_RULES = (
    "Paper only. Each leg's last price, bid and ask are kept at the fill (t+0) and a minute after (t+60s), going in "
    "and coming out; the result is given at last prices and at the quotes (the ask for a buy, the bid for a sell).",
    "Costs: Rs 20 an order, the options' STT, exchange fee, SEBI fee, GST and stamp duty, plus slippage of 0.5% of "
    "the premium on each fill of each leg (in the last-price result; the result at the quotes pays the spread).",
    "Bars are named by their start: a decision is made at its bar's close and filled at the quote asked then.",
)
CONDOR_RULES = (
    "Day: the last session before a NIFTY weekly expiry, only when the expiry is the next calendar day.",
    "Decision at the 15:19 bar's close: K = round(NIFTY/50)*50; P = CE(K) + PE(K), from last trades no more than "
    "3 minutes old.",
    "Entry at 15:20, current weekly: sell the CE K+100 and the PE K-100, buy the CE K+500 and the PE K-500.",
    "Size: (400 - credit) x quantity = 10% of capital (5% is the research's recommendation for real money), in "
    "whole lots at or under it: about 4 lots on the paper capital of Rs 10 lakh.",
    "Exit on the expiry day: the first 1-minute NIFTY close more than P away from K closes all legs the next minute; "
    "else all close at 15:20.",
    "One trade is the four legs, entry to exit.",
)
WING_RULES = (
    "Day: a NIFTY weekly expiry day.",
    "At each 5-minute close, the 12:00 bar to the 14:50 bar: K = round(NIFTY/50)*50; wing = ln(PE(K-200)/CE(K+200)), "
    "current weekly, from last trades no more than 3 minutes old.",
    "z = (wing - mean)/sd by the bar's hour: 11:15-12:14 -0.0089/0.5446; 12:15-13:14 +0.0098/0.5687; "
    "13:15-14:14 +0.0194/0.5578; 14:15-15:14 -0.0056/0.4913.",
    "z >= +1.576 buys the CE K-100; z <= -1.703 buys the PE K+100; filled the next minute.",
    "Exit 45 minutes after the fill, 15:14 at the latest. No stop. One position at a time. Rs 25,000 of premium a "
    "trade, in whole lots at or under it.",
)


@dataclass(frozen=True, slots=True)
class Experiment:
    key: str
    name: str
    instrument: str
    plain: str
    sessions_before: int    # 0: on the expiry day; 1: on the session before it
    start_min: int          # the window's first minute (Indian time)
    end_min: int            # and its last (the same minute for a single moment)
    rules: str = ""         # the exact rules, from the research thread; "" while they are pending
    code: str = ""          # the research thread's name for it
    params: tuple[tuple[str, Any], ...] = ()  # the numbers the engine uses, so a change to one changes the print

    @property
    def pending(self) -> bool:
        return not self.rules

    def fingerprint(self) -> str:
        """The experiment as set, in 12 hex digits: a change to its rules, its numbers or its window changes it."""
        spec = {"key": self.key, "instrument": self.instrument, "sessions_before": self.sessions_before,
                "window": [self.start_min, self.end_min], "rules": self.rules, "params": dict(self.params)}
        return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


COMMON_PARAMS: tuple[tuple[str, Any], ...] = (
    ("underlying", UNDERLYING), ("lot", LOT), ("strike_step", STRIKE_STEP), ("fresh_sec", FRESH_SEC),
    ("snap_after_sec", SNAP_AFTER_SEC), ("slippage", SLIPPAGE), ("brokerage_per_order", BROKERAGE_PER_ORDER))
EXPERIMENTS: dict[str, Experiment] = {e.key: e for e in (
    Experiment("wing_ratio", "Expiry-day wing ratio", "NIFTY options, the expiring week",
               "On NIFTY's expiry day, every 5 minutes from 12:05 to 14:55, it compares the put 200 points below "
               "the money with the call 200 points above. When the put is unusually dear against the call it buys "
               "the call 100 points in the money; when unusually cheap, the put. Held 45 minutes, to 15:14 at most.",
               0, WING_FIRST_MIN, WING_LAST_MIN, "\n".join(WING_RULES + COMMON_RULES), "SHADOW_WING_RATIO",
               COMMON_PARAMS + (("bars", (WING_FIRST_MIN, WING_LAST_MIN, WING_BAR_MIN)),
                                ("away", (WING_AWAY, TRADE_AWAY)), ("hours", WING_HOURS), ("z", (Z_CALL, Z_PUT)),
                                ("hold_min", HOLD_MIN), ("cap_min", CAP_MIN), ("premium", PREMIUM))),
    Experiment("eve_condor", "Expiry-eve iron condor", "NIFTY options, the next day's expiry",
               "The session before NIFTY's expiry, at 15:20, it sells the call 100 points above and the put 100 "
               "points below the money and buys the call and the put 500 points out as cover. On the expiry day it "
               "closes them all once NIFTY closes a minute further from the strike than the 15:19 straddle's price, "
               "else at 15:20.",
               1, CONDOR_ENTRY_MIN, CONDOR_ENTRY_MIN, "\n".join(CONDOR_RULES + COMMON_RULES), "SHADOW_EVE_CONDOR",
               COMMON_PARAMS + (("entry_min", CONDOR_ENTRY_MIN), ("away", (SHORT_AWAY, LONG_AWAY)),
                                ("capital", PAPER_CAPITAL), ("risk", CONDOR_RISK),
                                ("watch", (WATCH_FROM_MIN, WATCH_TO_MIN)), ("exit_min", CONDOR_EXIT_MIN))),
)}


def next_window(exp: Experiment, now: int) -> tuple[int, int, int]:
    """The experiment's window that has not yet ended at ``now``: its start, its end (exclusive) and the NIFTY
    expiry it is for. Expiries follow the Tuesday schedule, moved to the session before a fixed-date holiday. The
    condor's eve must be the expiry's calendar day before: a Friday before a Monday expiry is sat out."""
    expiry = nifty_expiry(ist_day(now))
    while True:
        day = expiry
        for _ in range(exp.sessions_before):
            day = session_before(day)
        start = day_start_utc(day) + exp.start_min * 60
        end = day_start_utc(day) + (exp.end_min + 1) * 60
        if end > now and (exp.sessions_before == 0 or day == expiry - 1):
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
        _append(self.folder, SHADOW_FILE, stored, "a shadow paper trade")
        return stored


def read_shadow(path: Path) -> Iterable[dict[str, Any]]:
    """The shadow bucket's rows in ``path``; anything else in it is skipped."""
    for row in _lines(path):
        if row.get("bucket") == BUCKET and row.get("experiment") in EXPERIMENTS:
            yield row


# ----- the option quotes ----------------------------------------------------------------------------------------
@dataclass
class Job:
    """Quotes the experiments need now: for a decision (the current weekly's strikes) or an open position."""
    kind: str                 # warm (load the contract list), condor, wing, exit, snap
    experiment: str
    at: int                   # the moment the quotes are for
    spot: float               # NIFTY then: picks the strikes (and prices the practice desk)
    wanted: tuple[tuple[str, float], ...] = ()      # (CE or PE, strike) in the current weekly
    held: tuple[dict[str, Any], ...] = ()          # an open position's legs, as stored
    ref: str = ""                                   # the decision's key, or the position's id
    info: dict[str, Any] = field(default_factory=dict)


@dataclass
class Got:
    at: int                   # when the quotes came
    expiry: int | None        # the current weekly's expiry (epoch at its close); None for an open position's legs
    legs: dict[tuple[str, float], tuple[Contract, Quote | None]]


def legs(desk: OptionDesk, job: Job, watched: set[str], clock: Callable[[], float]) -> tuple[int | None,
                                                                                               list[Contract]]:
    """The contracts a job needs: an open position's legs as stored, or the wanted strikes of the current weekly (and
    its expiry). Loading the contract list can wait on the network."""
    if job.held:
        return None, [Contract(h["key"], UNDERLYING, h["kind"], float(h["strike"]), int(h["expiry"]), int(h["lot"]),
                               str(h.get("label") or "")) for h in job.held]
    listed = [c for c in desk.contracts(UNDERLYING, job.spot, watched) if c.expiry > clock()]
    if not listed:
        raise LookupError("no NIFTY option contracts are listed")
    expiry = min(c.expiry for c in listed)
    by = {(c.kind, c.strike): c for c in listed if c.expiry == expiry}
    return expiry, [by[w] for w in job.wanted if w in by]


def got_from(at: int, expiry: int | None, contracts: list[Contract], quotes: dict[str, Quote]) -> Got:
    """A job's quotes out of a snapshot taken at ``at`` (the option-chain recorder's, which asked for them too)."""
    return Got(at, expiry, {(c.kind, c.strike): (c, quotes.get(c.key)) for c in contracts})


def fresh(quote: Quote | None, moment: int) -> bool:
    """A last trade no more than 3 minutes before ``moment``."""
    return quote is not None and quote.ltp > 0 and quote.ltt is not None and quote.ltt >= moment - FRESH_SEC


def snap(at: int, quote: Quote | None) -> dict[str, Any] | None:
    if quote is None:
        return None
    return {"ts": at, "last": quote.ltp or None, "bid": quote.bid, "ask": quote.ask, "ltt": quote.ltt}


def result(legs: list[dict[str, Any]], qty: int, when: str) -> dict[str, float | None]:
    """A trade's result in rupees from its legs' quotes at ``when`` (t0 or t60), going in and coming out: at last
    prices less charges and slippage, and at the quotes (the ask for a buy, the bid for a sell) less charges."""
    gross = {"last": 0.0, "quotes": 0.0}
    cost = {"last": 0.0, "quotes": 0.0}
    whole = {"last": bool(legs), "quotes": bool(legs)}
    slip = 0.0
    for leg in legs:
        a, b, side = (leg.get("in") or {}).get(when) or {}, (leg.get("out") or {}).get(when) or {}, leg["side"]
        prices = {"last": (a.get("last"), b.get("last")),
                  "quotes": (a.get("ask") if side > 0 else a.get("bid"), b.get("bid") if side > 0 else b.get("ask"))}
        for view, (p_in, p_out) in prices.items():
            if not p_in or not p_out:
                whole[view] = False
                continue
            gross[view] += side * (p_out - p_in) * qty
            buy, sell = (p_in, p_out) if side > 0 else (p_out, p_in)
            cost[view] += charges("options", buy * qty, sell * qty)
            if view == "last":
                slip += SLIPPAGE * (p_in + p_out) * qty
    out: dict[str, float | None] = {}
    for view in ("last", "quotes"):
        out[f"gross_{view}"] = round(gross[view], 2) if whole[view] else None
        out[f"charges_{view}"] = round(cost[view], 2) if whole[view] else None
    out["slippage"] = round(slip, 2) if whole["last"] else None
    out["net_last"] = round(gross["last"] - cost["last"] - slip, 2) if whole["last"] else None
    out["net_quotes"] = round(gross["quotes"] - cost["quotes"], 2) if whole["quotes"] else None
    return out


# ----- the experiments ------------------------------------------------------------------------------------------
class ShadowRun:
    """Runs the two experiments on the live feed. ``due`` says which quotes are needed now (reading NIFTY's closes,
    which only the event loop may touch); the app asks for them off the loop (``fetch``) and hands them to ``done``.
    A failure anywhere here is logged by the caller and must never reach the scanner or the registered test."""

    def __init__(self, book: ShadowBook, folder: Path | None) -> None:
        self.book = book
        self.folder = folder
        self.positions: list[dict[str, Any]] = []
        self.decided: dict[str, int] = {}       # decision key -> when it was made (or found missed)
        self.checks: list[dict[str, Any]] = []  # the latest checks, newest last
        self.failed: dict[str, str] = {}        # job ref -> why its quotes could not be had
        self._retry_at = 0

    # ----- the files ---------------------------------------------------------------------------------------------
    def load(self) -> None:
        if self.folder is None:
            return
        try:
            saved = json.loads((self.folder / OPEN_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        if isinstance(saved, dict) and saved.get("v") == STATE_VERSION:
            self.positions = [p for p in saved.get("positions") or [] if p.get("experiment") in EXPERIMENTS]
            self.decided = {str(k): int(v) for k, v in (saved.get("decided") or {}).items()}
        self.checks = list(_lines(self.folder / LOG_FILE))[-CHECKS_KEPT:]

    def _save(self, now: int) -> None:
        self.decided = {k: v for k, v in self.decided.items() if v >= now - KEEP_DAYS * 86400}
        if self.folder is None:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.folder / (OPEN_FILE + ".tmp")
            tmp.write_text(json.dumps({"v": STATE_VERSION, "positions": self.positions, "decided": self.decided},
                                      separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self.folder / OPEN_FILE)
        except OSError:
            log.exception("could not save the shadow bucket's open positions")

    def _log(self, row: dict[str, Any]) -> None:
        self.checks = [*self.checks[-(CHECKS_KEPT - 1):], row]
        _append(self.folder, LOG_FILE, row, "a shadow check")

    # ----- what is due -----------------------------------------------------------------------------------------
    def due(self, now: int, nifty: Callable[[int], float | None]) -> Job | None:
        """The quotes needed now, if any. ``nifty(ts)`` is NIFTY's last price in ``ts``'s minute (None if the feed
        sent none in it)."""
        if now < self._retry_at:
            return None
        changed = False
        for pos in list(self.positions):
            job, moved = self._position_job(pos, now, nifty)
            changed = changed or moved
            if job is not None:
                if changed:
                    self._save(now)
                return job
        job, moved = self._decision_job(now, nifty)
        if changed or moved:
            self._save(now)
        return job

    def _position_job(self, pos: dict[str, Any], now: int,
                      nifty: Callable[[int], float | None]) -> tuple[Job | None, bool]:
        state = pos["state"]
        if state in ("entering", "exiting"):
            side = "in" if state == "entering" else "out"
            moment = int(pos[f"{side}_at"]) + SNAP_AFTER_SEC
            if now < moment:
                return None, False
            if now < moment + LATE_SEC:
                return self._held_job("snap", pos, moment, side), False
            reason = self.failed.pop(pos["id"] + side, "the app was not running then")
            pos.setdefault("notes", []).append(f"no second look a minute after the {_word(side)}: {reason}")
            if state == "entering":
                pos["state"] = "open"
            else:
                self._finish(pos, now)
            return None, True
        moved = self._watch(pos, now, nifty) if pos["experiment"] == "eve_condor" else False
        exit_at = pos.get("exit_at")
        if exit_at is None or now < exit_at:
            return None, moved
        if now < day_start_utc(ist_day(int(exit_at))) + MARKET_SHUT_MIN * 60:
            return self._held_job("exit", pos, int(exit_at), "out"), moved  # late if the app was not running
        reason = self.failed.pop(pos["id"] + "out", "the app was not running then")
        self._finish(pos, now, missed=f"no exit priced at {hhmm(exit_at)} or after it that day: {reason}")
        return None, True

    def _held_job(self, kind: str, pos: dict[str, Any], moment: int, side: str) -> Job:
        return Job(kind, pos["experiment"], moment, float(pos["decision"].get("nifty") or 0.0),
                   held=tuple(pos["legs"]), ref=pos["id"], info={"side": side})

    def _watch(self, pos: dict[str, Any], now: int, nifty: Callable[[int], float | None]) -> bool:
        """The condor on its expiry day: each finished 1-minute NIFTY close against K +- P. Minutes the feed did not
        price (the app was not running) are noted as gaps."""
        expiry_day = int(pos["expiry"])
        if pos.get("exit_at") is not None or ist_day(now) < expiry_day:
            return False
        start = day_start_utc(expiry_day)
        k, p = float(pos["decision"]["k"]), float(pos["decision"]["p"])
        last = (start + WATCH_TO_MIN * 60) // 60
        minute = max((start + WATCH_FROM_MIN * 60) // 60, int(pos.get("watched_to") or 0) + 1)
        upto = min(last, now // 60 - 1)
        moved = False
        while minute <= upto:
            close = nifty(minute * 60 + 59)
            pos["watched_to"] = minute
            moved = True
            if close is None:
                _gap(pos, minute)
            elif abs(close - k) > p:
                pos["exit_at"] = (minute + 1) * 60
                pos["exit_reason"] = (f"NIFTY closed {close:,.2f} at the {hhmm(minute * 60)} bar, "
                                      f"{abs(close - k):,.2f} from K: more than P ({p:,.2f})")
                pos["trigger"] = {"bar": hhmm(minute * 60), "nifty": close}
                return True
            minute += 1
        if int(pos.get("watched_to") or 0) >= last:
            unseen = int(pos.get("unseen") or 0)
            pos["exit_at"] = start + CONDOR_EXIT_MIN * 60
            pos["exit_reason"] = ("NIFTY stayed within P of K" + (
                f" in every minute the feed priced ({unseen} it did not)" if unseen else "")
                + ": closed at 15:20 on the expiry day")
            moved = True
        return moved

    def _decision_job(self, now: int, nifty: Callable[[int], float | None]) -> tuple[Job | None, bool]:
        day = ist_day(now)
        if not is_session(day) or day < RULES_DAY:
            return None, False
        start, expiry = day_start_utc(day), nifty_expiry(day)
        if expiry == day + 1:
            return self._condor_job(day, start + CONDOR_ENTRY_MIN * 60, now, nifty)
        if expiry == day:
            return self._wing_job(day, start, now, nifty)
        return None, False

    def _condor_job(self, day: int, moment: int, now: int,
                    nifty: Callable[[int], float | None]) -> tuple[Job | None, bool]:
        key = f"eve_condor:{day}"
        if key in self.decided:
            return None, False
        warm = self._warm(day, moment, now, nifty)
        if warm is not None or now < moment:
            return warm, False
        decision = {"ts": moment, "bar": "15:19"}
        if now >= moment + LATE_SEC and day <= RULES_DAY:  # an app updated after 15:20 the day the rules came
            self.decided[key] = now
            return None, True
        if now >= moment + LATE_SEC:
            reason = self.failed.pop(key, "the app was not running at 15:20")
            self._skip("eve_condor", day, decision, f"missed: {reason}", "missed", now)
            return None, True
        spot = nifty(moment - 1)
        if spot is None:
            self._skip("eve_condor", day, decision, "no NIFTY price from the feed in the 15:19 minute", "skipped", now)
            return None, True
        k = strike_of(spot)
        wanted = (("CE", k), ("PE", k), ("CE", k + SHORT_AWAY), ("PE", k - SHORT_AWAY), ("CE", k + LONG_AWAY),
                  ("PE", k - LONG_AWAY))
        return Job("condor", "eve_condor", moment, spot, wanted, ref=key, info={"nifty": spot, "k": k}), False

    def _wing_job(self, day: int, start: int, now: int,
                  nifty: Callable[[int], float | None]) -> tuple[Job | None, bool]:
        warm = self._warm(day, start + (WING_FIRST_MIN + WING_BAR_MIN) * 60, now, nifty)
        if warm is not None:
            return warm, False
        moved = False
        for label in range(WING_FIRST_MIN, WING_LAST_MIN + 1, WING_BAR_MIN):
            moment = start + (label + WING_BAR_MIN) * 60
            key = f"wing_ratio:{day}:{label}"
            if now < moment:
                break
            if key in self.decided:
                continue
            bar = _clock(label)
            self.decided[key] = now  # made below, or missed; a failed request takes it back
            if now >= moment + LATE_SEC:
                reason = self.failed.pop(key, "the app was not running then")
                self._log({"experiment": "wing_ratio", "day": day, "ts": moment, "bar": bar, "action": "missed",
                           "note": reason})
                moved = True
                continue
            spot = nifty(moment - 1)
            if spot is None:
                self._log({"experiment": "wing_ratio", "day": day, "ts": moment, "bar": bar, "action": "skipped",
                           "note": "no NIFTY price from the feed in the bar's last minute"})
                return None, True
            k = strike_of(spot)
            wanted = (("PE", k - WING_AWAY), ("CE", k + WING_AWAY), ("CE", k - TRADE_AWAY), ("PE", k + TRADE_AWAY))
            return Job("wing", "wing_ratio", moment, spot, wanted, ref=key,
                       info={"nifty": spot, "k": k, "label": label}), moved
        return None, moved

    def _warm(self, day: int, moment: int, now: int, nifty: Callable[[int], float | None]) -> Job | None:
        """Loads the contract list a little before a decision, once a day, so the decision is not slowed by it."""
        key = f"warm:{day}"
        if key in self.decided or not moment - WARM_MIN * 60 <= now < moment - 60:
            return None
        spot = nifty(now) or nifty(now - 60)
        if spot is None:
            return None
        self.decided[key] = now
        return Job("warm", "", moment, spot, ref=key)

    # ----- the quotes in hand ----------------------------------------------------------------------------------
    def done(self, job: Job, got: Got | BaseException, now: int) -> bool:
        """Take in a job's quotes (or why they could not be had). Returns whether the tab's view changed."""
        if isinstance(got, BaseException):
            self._retry_at = now + RETRY_SEC
            if job.kind != "warm":
                self.failed[job.ref + job.info.get("side", "")] = (
                    f"the quote request failed ({type(got).__name__}: {got})"[:200])
                if job.kind == "wing":
                    self.decided.pop(job.ref, None)  # asked again while its moment lasts
                log.warning("shadow %s quotes for %s failed: %s", job.kind, job.ref, got)
            return False
        self.failed.pop(job.ref + job.info.get("side", ""), None)
        if job.kind == "warm":
            return False
        handler = {"condor": self._condor, "wing": self._wing, "exit": self._exited, "snap": self._snapped}[job.kind]
        handler(job, got, now)
        self._save(now)
        return True

    def _condor(self, job: Job, got: Got, now: int) -> None:
        day = ist_day(job.at)
        self.decided[job.ref] = now
        k, spot = float(job.info["k"]), float(job.info["nifty"])
        decision: dict[str, Any] = {"ts": job.at, "bar": "15:19", "nifty": spot, "k": k}
        if got.expiry is None or ist_day(got.expiry) != day + 1:
            self._skip("eve_condor", day, decision,
                       f"the current weekly expires {_day_text(got.expiry)}, not the next calendar day", "skipped", now)
            return
        ce, pe = _quote(got, "CE", k), _quote(got, "PE", k)
        decision.update(ce_k=snap(got.at, ce), pe_k=snap(got.at, pe))
        if ce is None or pe is None or not (fresh(ce, job.at) and fresh(pe, job.at)):
            self._skip("eve_condor", day, decision,
                       "the K call's or put's last trade is missing or more than 3 minutes old", "skipped", now)
            return
        decision["p"] = round(ce.ltp + pe.ltp, 2)
        legs = []
        for kind, strike, side in (("CE", k + SHORT_AWAY, -1), ("PE", k - SHORT_AWAY, -1), ("CE", k + LONG_AWAY, 1),
                                   ("PE", k - LONG_AWAY, 1)):
            pair = got.legs.get((kind, strike))
            if pair is None or pair[1] is None or not pair[1].ltp:
                self._skip("eve_condor", day, decision, f"no quote for the {strike:.0f} {kind}", "skipped", now)
                return
            legs.append(_leg(pair, side, got.at))
        credit = round(sum(-leg["side"] * leg["in"]["t0"]["last"] for leg in legs), 2)
        decision["credit"] = credit
        if not 0 < credit < WIDTH:
            self._skip("eve_condor", day, decision, f"a credit of {credit} is outside 0 to {WIDTH}", "skipped", now)
            return
        exact = CONDOR_RISK * PAPER_CAPITAL / ((WIDTH - credit) * LOT)
        self._open("eve_condor", job, got, decision, legs, exact, day + 1, None, "")
        self._log({"experiment": "eve_condor", "day": day, "ts": job.at, "bar": "15:19", "action": "entered",
                   "nifty": spot, "k": k, "p": decision["p"], "credit": credit})

    def _wing(self, job: Job, got: Got, now: int) -> None:
        day, label = ist_day(job.at), int(job.info["label"])
        self.decided[job.ref] = now
        k, spot = float(job.info["k"]), float(job.info["nifty"])
        pe, ce = _quote(got, "PE", k - WING_AWAY), _quote(got, "CE", k + WING_AWAY)
        row: dict[str, Any] = {"experiment": "wing_ratio", "day": day, "ts": job.at, "bar": _clock(label),
                               "nifty": spot, "k": k, "pe": pe.ltp if pe else None, "pe_ltt": pe.ltt if pe else None,
                               "ce": ce.ltp if ce else None, "ce_ltt": ce.ltt if ce else None}
        if got.expiry is None or ist_day(got.expiry) != day:
            self._log({**row, "action": "skipped", "note": f"the current weekly expires {_day_text(got.expiry)}"})
            return
        if pe is None or ce is None or not (fresh(pe, job.at) and fresh(ce, job.at)):
            self._log({**row, "action": "skipped", "note": "a wing's last trade is missing or more than 3 minutes old"})
            return
        mean, sd = hour_of(label)
        wing = math.log(pe.ltp / ce.ltp)
        z = (wing - mean) / sd
        signal = "CE" if z >= Z_CALL else "PE" if z <= Z_PUT else None
        row.update(wing=round(wing, 5), z=round(z, 3), mean=mean, sd=sd, signal=signal)
        if signal is None:
            self._log({**row, "action": "none"})
            return
        if any(p["experiment"] == "wing_ratio" and p["state"] in ("entering", "open") for p in self.positions):
            self._log({**row, "action": "held", "note": "a position is open: one at a time"})
            return
        strike = k - TRADE_AWAY if signal == "CE" else k + TRADE_AWAY
        pair = got.legs.get((signal, strike))
        if pair is None or pair[1] is None or not pair[1].ltp:
            self._log({**row, "action": "skipped", "note": f"no quote for the {strike:.0f} {signal}"})
            return
        leg = _leg(pair, 1, got.at)
        exact = PREMIUM / (leg["in"]["t0"]["last"] * LOT)
        exit_at = min(got.at + HOLD_MIN * 60, day_start_utc(day) + CAP_MIN * 60)
        reason = "45 minutes after the fill" if exit_at == got.at + HOLD_MIN * 60 else "15:14, the latest exit"
        decision = {"ts": job.at, "bar": _clock(label), "nifty": spot, "k": k, "wing": row["wing"], "z": row["z"],
                    "pe": pe.ltp, "ce": ce.ltp, "signal": signal}
        self._open("wing_ratio", job, got, decision, [leg], exact, day, exit_at, reason)
        self._log({**row, "action": "bought", "contract": leg["label"]})

    def _open(self, experiment: str, job: Job, got: Got, decision: dict[str, Any], legs: list[dict[str, Any]],
              exact: float, expiry_day: int, exit_at: int | None, reason: str) -> None:
        lots = max(1, math.floor(exact))
        self.positions.append({"id": f"{job.ref}:{job.at}", "experiment": experiment, "day": ist_day(job.at),
                               "expiry": expiry_day, "state": "entering", "decided_at": job.at, "in_at": got.at,
                               "lots": lots, "lots_exact": round(exact, 3), "lot": LOT, "qty": lots * LOT,
                               "decision": decision, "legs": legs, "exit_at": exit_at, "exit_reason": reason})

    def _exited(self, job: Job, got: Got, now: int) -> None:
        pos = self._find(job.ref)
        if pos is None:
            return
        for leg in pos["legs"]:
            leg.setdefault("out", {})["t0"] = snap(got.at, _quote(got, leg["kind"], float(leg["strike"])))
        pos["out_at"], pos["state"] = got.at, "exiting"
        if got.at - int(job.at) > LATE_SEC:
            pos.setdefault("notes", []).append(f"exit priced {got.at - int(job.at)} s after its moment: the app was "
                                               "not running then")

    def _snapped(self, job: Job, got: Got, now: int) -> None:
        pos = self._find(job.ref)
        if pos is None:
            return
        side = job.info["side"]
        for leg in pos["legs"]:
            leg.setdefault(side, {})["t60"] = snap(got.at, _quote(got, leg["kind"], float(leg["strike"])))
        if side == "in":
            pos["state"] = "open"
        else:
            self._finish(pos, now)

    def _find(self, ref: str) -> dict[str, Any] | None:
        return next((p for p in self.positions if p["id"] == ref), None)

    def _finish(self, pos: dict[str, Any], now: int, missed: str = "") -> None:
        self.positions = [p for p in self.positions if p is not pos]
        row: dict[str, Any] = {
            "experiment": pos["experiment"], "status": "missed" if missed else "closed", "day": pos["day"],
            "expiry": pos["expiry"], "decision": pos["decision"], "lots": pos["lots"], "lots_exact": pos["lots_exact"],
            "lot": pos["lot"], "qty": pos["qty"], "in_at": pos["in_at"], "out_at": pos.get("out_at"),
            "exit_at": pos.get("exit_at"), "exit_reason": pos.get("exit_reason"), "trigger": pos.get("trigger"),
            "legs": pos["legs"], "gaps": pos.get("gaps", []), "notes": [*pos.get("notes", []), *([missed] if missed
                                                                                                else [])]}
        if not missed:
            row["pnl"] = {when: result(pos["legs"], int(pos["qty"]), when) for when in ("t0", "t60")}
        self.book.add(row)
        self._log({"experiment": pos["experiment"], "day": ist_day(now), "ts": now, "action": row["status"],
                   "net_last": _net(row, "net_last")})

    def _skip(self, experiment: str, day: int, decision: dict[str, Any], note: str, status: str, now: int) -> None:
        self.decided[f"{experiment}:{day}"] = now
        self.book.add({"experiment": experiment, "status": status, "day": day, "decision": decision, "note": note})
        self._log({"experiment": experiment, "day": day, "ts": decision.get("ts", now), "action": status,
                   "note": note})

    # ----- the tab ---------------------------------------------------------------------------------------------
    def view(self, now: int) -> dict[str, Any]:
        """Each experiment's rules, next window, open position, latest check and its own tally in rupees, under its
        current rules only."""
        out = []
        for key, exp in EXPERIMENTS.items():
            start, end, expiry = next_window(exp, now)
            mine = [r for r in self.book.records if r.get("experiment") == key]
            current = [r for r in mine if r.get("rules_fingerprint") == exp.fingerprint()]
            closed = [r for r in current if r.get("status") == "closed" and _net(r, "net_last") is not None]
            nets = [float(_net(r, "net_last") or 0.0) for r in closed]
            at_quotes = [q for r in closed if (q := _net(r, "net_quotes")) is not None]
            checks = [c for c in self.checks if c.get("experiment") == key]
            out.append({"key": key, "code": exp.code, "name": exp.name, "instrument": exp.instrument,
                        "plain": exp.plain, "rules": exp.rules.split("\n") if exp.rules else [],
                        "pending": exp.pending, "fingerprint": exp.fingerprint(),
                        "window": day_hhmm(start) + (f"-{hhmm(end - 60)}" if end - start > 60 else ""),
                        "starts": start, "expiry": day_hhmm(day_start_utc(expiry))[:6], "live": start <= now < end,
                        "open": [position_view(p) for p in self.positions if p["experiment"] == key],
                        "last_check": check_view(checks[-1]) if checks else None,
                        "recent": [trade_view(r) for r in reversed(current[-5:])],
                        "n": len(closed), "wins": sum(1 for x in nets if x > 0),
                        "mean_net": round(sum(nets) / len(nets), 2) if nets else None,
                        "total_net": round(sum(nets), 2),
                        "mean_net_quotes": round(sum(at_quotes) / len(at_quotes), 2) if at_quotes else None,
                        "skipped": sum(1 for r in current if r.get("status") == "skipped"),
                        "missed": sum(1 for r in current if r.get("status") == "missed"),
                        "older_rules": len(mine) - len(current),
                        "note": "Rules pending from the research thread: nothing is traded." if exp.pending else ""})
        return {"experiments": out, "capital": PAPER_CAPITAL,
                "note": "Shadow bucket: paper experiments kept apart from the registered test and never counted with "
                        "it. Rupees after costs at last prices (and at the bid and ask): the condor on a paper "
                        "capital of Rs 10 lakh, the wing ratio Rs 25,000 of premium a trade."}


# ----- views and small helpers ----------------------------------------------------------------------------------
def position_view(pos: dict[str, Any]) -> dict[str, Any]:
    d, legs = pos["decision"], pos["legs"]
    names = ", ".join(f"{'sell' if leg['side'] < 0 else 'buy'} {leg['strike']:.0f} {leg['kind']} at "
                      f"{leg['in']['t0']['last']:,.2f}" for leg in legs)
    if pos["experiment"] == "eve_condor":
        k, p = float(d["k"]), float(d["p"])
        exit_text = (pos.get("exit_reason") or "") if pos.get("exit_at") else (
            f"on the expiry day it closes the minute after NIFTY closes outside {k - p:,.2f} to {k + p:,.2f}, "
            "else at 15:20")
        text = f"{pos['lots']} lots: {names}. Credit {d['credit']:,.2f}; K {k:,.0f}, P {p:,.2f}; {exit_text}."
    else:
        text = (f"{pos['lots']} lots: {names} (z {d['z']:+.2f} at the {d['bar']} bar). Exit at "
                f"{hhmm(pos.get('exit_at'))}, {pos.get('exit_reason') or ''}.")
    return {"id": pos["id"], "state": pos["state"], "since": day_hhmm(int(pos["in_at"])), "lots": pos["lots"],
            "text": text, "gaps": len(pos.get("gaps", []))}


def check_view(c: dict[str, Any]) -> dict[str, Any]:
    words = {"none": "no signal", "held": "a signal, but a position is open", "bought": "bought",
             "entered": "entered", "skipped": "skipped", "missed": "missed", "closed": "closed"}
    detail = str(c.get("note") or "")
    if c.get("z") is not None:
        detail = f"z {c['z']:+.2f}" + (f"; {detail}" if detail else "")
    return {"when": day_hhmm(int(c.get("ts") or 0)), "bar": c.get("bar") or "",
            "action": words.get(str(c.get("action")), str(c.get("action"))), "detail": detail}


def trade_view(r: dict[str, Any]) -> dict[str, Any]:
    pnl = (r.get("pnl") or {}).get("t0") or {}
    legs = r.get("legs") or []
    what = ", ".join(f"{'sell' if leg['side'] < 0 else 'buy'} {leg['strike']:.0f} {leg['kind']}" for leg in legs)
    return {"day": day_hhmm(day_start_utc(int(r.get("day") or 0)))[:6], "status": r.get("status"),
            "what": f"{r.get('lots')} lots: {what}" if legs else "",
            "exit": r.get("exit_reason") or "", "note": r.get("note") or "; ".join(r.get("notes") or []),
            "net_last": pnl.get("net_last"), "net_quotes": pnl.get("net_quotes")}


def strike_of(spot: float) -> float:
    """K = round(NIFTY / 50) * 50, as the research wrote it (Python rounds a half to the even side)."""
    return float(round(spot / STRIKE_STEP) * STRIKE_STEP)


def hour_of(label: int) -> tuple[float, float]:
    """The wing's mean and sd for a 5-minute bar starting at ``label`` (minutes of the Indian day)."""
    for start, mean, sd in reversed(WING_HOURS):
        if label >= start:
            return mean, sd
    raise ValueError(f"no wing hour for the {_clock(label)} bar")


def hhmm(ts: int | None) -> str:
    if ts is None:
        return "--:--"
    return _clock(ist_seconds_of_day(int(ts)) // 60)


def day_hhmm(ts: int) -> str:
    return (date(1970, 1, 1) + timedelta(days=ist_day(ts))).strftime("%d %b ") + hhmm(ts)


def _clock(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _day_text(expiry: int | None) -> str:
    return "unknown" if expiry is None else day_hhmm(expiry)[:6]


def _word(side: str) -> str:
    return "fill" if side == "in" else "exit"


def _quote(got: Got, kind: str, strike: float) -> Quote | None:
    pair = got.legs.get((kind, strike))
    return pair[1] if pair is not None else None


def _leg(pair: tuple[Contract, Quote | None], side: int, at: int) -> dict[str, Any]:
    c, q = pair
    return {"kind": c.kind, "strike": c.strike, "side": side, "key": c.key, "label": c.label, "expiry": c.expiry,
            "lot": c.lot, "in": {"t0": snap(at, q)}, "out": {}}


def _gap(pos: dict[str, Any], minute: int) -> None:
    pos["unseen"] = int(pos.get("unseen") or 0) + 1
    gaps = pos.setdefault("gaps", [])
    if gaps and gaps[-1][1] == hhmm((minute - 1) * 60):
        gaps[-1][1] = hhmm(minute * 60)
    else:
        gaps.append([hhmm(minute * 60), hhmm(minute * 60)])


def _net(r: dict[str, Any], key: str) -> float | None:
    value = ((r.get("pnl") or {}).get("t0") or {}).get(key)
    return float(value) if value is not None else None


def _lines(path: Path) -> Iterable[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def _append(folder: Path | None, name: str, row: dict[str, Any], what: str) -> None:
    if folder is None:
        return
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / name, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, separators=(",", ":")) + "\n")
    except OSError:
        log.exception("could not save %s", what)
