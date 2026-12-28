"""The Trading ideas tab: runs the two paper strategies of ``obscan.strategies`` on the feed's prices about once a
second, turns what happened into alerts, keeps every finished paper trade, and builds the tab's message: the day's rows
with their running result after costs, the registered forward tally per strategy, and the shadow bucket
(``obscan.shadow``), which is shown beside the tally and never counted in it. Each idea also carries its trade in plain
words (``obscan.howto``) and its evidence and confidence grade (``obscan.confidence``): display only.

Display and alerts only. Nothing here places an order, and nothing here reaches an order-block alert, tier, grade,
plan, cost estimate or their forward test (``tests/test_strategydesk.py`` checks the imports). The strategies' alerts
go straight to the phone and Telegram, beside the zone alerts' router, so they neither use its hourly caps nor wait for
its time windows: an idea is only worth having before 09:07."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from .confidence import (
    GRADE_RULE,
    RESEARCH,
    evidence,
    grade,
    registered_fit,
    registered_forward,
    shadow_fit,
    shadow_forward,
)
from .config import AUCTION_MIN, NSE_CLOSE_MIN, NSE_OPEN_MIN, ORDERS_SHUT_MIN, PRE_OPEN_MIN
from .costs import charges
from .drivers import PriceBook
from .howto import row_how, rule_how, shadow_how
from .shadow import UNDERLYING, ShadowBook, ShadowRun
from .strategies import (
    ALERT_FROM_MIN,
    CLOSED,
    DROPPED,
    EXIT_MIN,
    GAP_MAX_PCT,
    GAP_MIN_PCT,
    LARGE_GAP_MIN_PCT,
    MIN_MARKET_STOCKS,
    MIN_VALUE_CR,
    MISSED,
    OPEN,
    REGISTERED,
    REGISTERED_FROM,
    RESEARCH_COST_BPS,
    RESULTS_GAP_MAX_PCT,
    RULES,
    TOP_N,
    WATCH,
    WEAK_OPEN_PCT,
    CloseRefs,
    Filing,
    Filings,
    Quotes,
    Signal,
    StrategyBook,
    day_hhmm,
    hhmm,
    is_session,
    prev_session_close,
    record,
    result_bps,
    standing,
    tally,
)
from .timeutil import day_start_utc, fmt_ist, ist_day, ist_seconds_of_day

log = logging.getLogger(__name__)

TRADES_FILE = "trades.jsonl"   # one finished paper trade a line, kept for the forward tally
TODAY_FILE = "today.json"      # the day's rows, so a restart mid-session keeps its open paper trades
REFS_FILE = "close1529.json"   # the last session's 15:29 prices: the next session's gaps are read from them
TRADE_VALUE = 200_000.0        # rupees a paper trade, as the research sized them
SLIPPAGE_BPS = 3.0             # a side, on top of the broker's charges, as the research took
SCHEMA = 1
PROTOCOL_DOC = "docs/signals-forward-test.md"
HISTORY_SHOWN = 40
NOT_ADVICE = "Not financial advice."
SIDE_WORD = {1: "Buy", -1: "Sell"}
STATE_WORD = {WATCH: "Idea", OPEN: "Paper trade open", CLOSED: "Closed", DROPPED: "Dropped", MISSED: "Missed"}
STANDING_WORD = {"counted": "counted", "unchecked": "registered settings, not counted (a check could not be made)",
                 "changed": "changed settings: listed apart, never counted",
                 "before": "before the registered test began: not counted"}
EXIT_NOTE = ("Both rules exit at the 15:14 close, the last price before 15:15: ahead of the brokers' square-off of "
             "intraday (MIS) positions, published from 15:15 to 15:26 by broker and segment (check yours: brokers "
             "change it). The research's rerun put it within 2 bps of the 15:00-15:30 VWAP it first tested. Keep "
             "the app running past 15:30 all the same: it records the 15:29 prices the next session's gaps are read "
             "from.")
TITLE = {
    "new": "{name}: {what} {when}",
    "late": "{name}: {what} seen late",
    "entered": "{name}: paper {trades} opened",
    "dropped": "{name}: {ideas} dropped at the auction",
    "closed": "{name}: paper {trades} closed",
    "missed": "{name}: paper {trades} missed",
}
RULE_TERMS = {  # what a rule takes, in words, for an idea's fit against what was tested
    "results_short": f"a gap under {RESULTS_GAP_MAX_PCT:g}% either way from the 15:29 price, NIFTY no more than "
                     f"{abs(WEAK_OPEN_PCT):g}% down",
    "gap_fade": f"a gap {GAP_MIN_PCT:g}% to {GAP_MAX_PCT:g}% down from the 15:29 price ({LARGE_GAP_MIN_PCT:g}% to "
                f"{GAP_MAX_PCT:g}% for a NIFTY 50 stock), with the market down too",
}
FEED_NOTE = {
    "upstox": "Upstox sends the auction's live indicative price from 09:00, so an idea can arrive while the pre-open "
              "still takes orders.",
    "kite": "Kite states the auction's price only at about 09:08, after the pre-open stops taking orders: gap-fade "
            "and results-short ideas arrive too late to enter as tested (shown and paper traded, not reachable). "
            "Pick Upstox as the data feed in Settings to get them by 09:07.",
}


@dataclass(frozen=True, slots=True)
class Context:
    """What the tab says beside the rows, from the controller: the feed, the news record and the money."""

    feed: str                      # "upstox", "kite", "sim" or "none"
    news: str                      # "on", "off" or "no_nse" (news on, the NSE filings source not ticked)
    covered: tuple[int, int] | None
    trade_value: float
    instrument: str                # whose costs the paper trades pay: "cash" or "futures"
    universe: int                  # stocks the feed prices
    alerts: bool


def paper_cost_bps(instrument: str, value: float = TRADE_VALUE) -> float:
    """A paper trade's round trip in bps: the broker's full intraday charges at ``value`` (cash, or the stock future
    when that is how you trade) plus 3 bps slippage a side, as the research took, and never less than the research's
    own 17 bps."""
    kind = "futures" if instrument == "futures" else "cash"
    return round(max(charges(kind, value, value) / value * 1e4 + 2 * SLIPPAGE_BPS, RESEARCH_COST_BPS), 1)


class StrategyDesk:
    def __init__(self, folder: Path | None, cost_bps: Callable[[float], float],
                 weights: dict[str, float] | None = None, min_market: int = MIN_MARKET_STOCKS,
                 universe: Iterable[str] | None = None) -> None:
        self.folder = folder  # strategies/ beside the settings; None keeps nothing (tests)
        self.book = StrategyBook(cost_bps, weights, min_market, universe)
        self.shadow = ShadowBook(folder)
        self.shadow_run = ShadowRun(self.shadow, folder)  # the shadow bucket's two NIFTY options experiments
        self.records: list[dict[str, Any]] = []
        self.refs: CloseRefs | None = None  # the latest session's 15:29 prices the app recorded
        self.loaded = False
        self._saved: tuple[Any, ...] | None = None  # the rows as last saved: a change is saved on the next step

    # ----- the record -----------------------------------------------------------------------------------------
    def load(self, now: int) -> None:
        """The finished paper trades, and today's rows when the app restarts during the day."""
        self.loaded = True
        if self.folder is None:
            return
        self.records = list(_read_lines(self.folder / TRADES_FILE))
        self.shadow.load()
        self.shadow_run.load()
        self.refs = _read_refs(self.folder / REFS_FILE)
        try:
            saved = json.loads((self.folder / TODAY_FILE).read_text(encoding="utf-8"))
            if saved.get("v") == SCHEMA and saved.get("day") == ist_day(now):
                self._restore(saved)
        except (OSError, ValueError, TypeError, KeyError):
            pass  # no day saved, or a damaged one: start the day fresh

    def _restore(self, saved: dict[str, Any]) -> None:
        """Today's rows as saved. A row of a rule the app no longer runs (the order-win fade, dropped on 28 Dec 2026)
        is left out: it was never part of the registered test."""
        signals = {}
        for row in saved["signals"]:
            if row.get("rule") not in RULES:
                continue
            sig = Signal(**{**row, "filings": tuple(Filing(**f) for f in row["filings"])})
            signals[sig.key] = sig
        b = self.book
        b.day, b.signals, b.locked = int(saved["day"]), signals, bool(saved["locked"])
        b.preopen_seen, b.nifty = bool(saved["preopen_seen"]), (saved["nifty"][0], saved["nifty"][1])
        market = saved.get("market") or [None, 0]
        b.market = (market[0], int(market[1]))

    def _save_today(self) -> None:
        if self.folder is None or self.book.day is None:
            return
        b = self.book
        data = {"v": SCHEMA, "day": b.day, "locked": b.locked, "preopen_seen": b.preopen_seen,
                "nifty": list(b.nifty), "market": list(b.market), "signals": [asdict(s) for s in b.signals.values()]}
        _write_atomic(self.folder / TODAY_FILE, json.dumps(data, separators=(",", ":")))

    def _finish(self, sig: Signal) -> None:
        """A paper trade that closed or was missed, saved once (a restart cannot count it twice)."""
        if any(r["rule"] == sig.rule and r["symbol"] == sig.symbol and r["day"] == sig.day for r in self.records):
            return
        row = {**record(sig), "state": sig.state, "note": sig.note, "v": SCHEMA}
        self.records.append(row)
        if self.folder is None:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with open(self.folder / TRADES_FILE, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, separators=(",", ":")) + "\n")
        except OSError:
            log.exception("could not save a paper trade")

    # ----- the 15:29 prices -----------------------------------------------------------------------------------
    def keep_refs(self, now: int, book: PriceBook) -> bool:
        """After 15:30, the day's last prices before 15:30 (once a day, when the feed streamed at 15:29): the next
        session's gaps are read from them. True when they were taken now."""
        day = ist_day(now)
        if ist_seconds_of_day(now) // 60 < NSE_CLOSE_MIN or (self.refs is not None and self.refs.day >= day):
            return False
        taken = book.close_refs(day)
        if taken is None:
            return False
        self.refs = CloseRefs(day, *taken)
        if self.folder is not None:
            try:
                _write_atomic(self.folder / REFS_FILE, json.dumps(
                    {"v": SCHEMA, "day": day, "prices": self.refs.prices, "values": self.refs.values},
                    separators=(",", ":")))
            except OSError:
                log.exception("could not save the 15:29 prices")
        return True

    def refs_for(self, day: int) -> CloseRefs | None:
        """The 15:29 prices of the session before ``day``, when the app recorded them."""
        refs = self.refs
        return refs if refs is not None and refs.day == ist_day(prev_session_close(day)) else None

    # ----- the day --------------------------------------------------------------------------------------------
    def step(self, now: int, quotes: Quotes, filings: Filings | None) -> list[tuple[str, Signal]]:
        events = self.book.step(now, quotes, filings)
        for kind, sig in events:
            if kind in ("closed", "missed"):
                self._finish(sig)
        b = self.book
        state = (b.day, b.locked, b.preopen_seen,
                 tuple((s.key, s.state, s.entry, s.exit, s.alerted, s.checked) for s in b.signals.values()))
        if state != self._saved:
            try:
                self._save_today()
                self._saved = state
            except OSError:
                log.exception("could not save the day's strategy rows")
        return events

    def alerts(self, events: Sequence[tuple[str, Signal]], now: int, trade_value: float, send: bool,
               turnover: Callable[[str], float | None] | None = None) -> list[dict[str, Any]]:
        """What happened, as alerts: one per strategy and kind of event. A new idea, seen while its tested entry can
        still be had, is loud; the rest arrive quietly. ``turnover``: a stock's rupees crore traded the session
        before, for a new idea's confidence grade."""
        groups: dict[tuple[str, str], list[Signal]] = {}
        for kind, sig in events:
            groups.setdefault((kind, sig.rule), []).append(sig)
        out = []
        reason = "strategy alerts are on" if send else "strategy alerts are off (Settings, Trading ideas)"
        for (kind, rule), sigs in groups.items():
            out.append({"kind": "strategy", "event": kind, "rule": rule, "tier": "high" if kind == "new" else "low",
                        "symbol": sigs[0].symbol if len(sigs) == 1 else "", "symbols": [s.symbol for s in sigs],
                        "ts": now, "time": fmt_ist(now), "title": alert_title(kind, rule, sigs),
                        "text": "\n".join(event_line(kind, s, trade_value,
                                                     _confidence(kind, s, now, trade_value, turnover))
                                          for s in sigs),
                        "route": {"phone": {"send": send, "reason": reason},
                                  "telegram": {"send": send, "reason": reason}},
                        "practice": False})
        return out

    # ----- the tab ----------------------------------------------------------------------------------------------
    def message(self, now: int, quotes: Quotes | None, ctx: Context) -> dict[str, Any]:
        if ctx.feed == "sim":
            return sample_message(now, ctx)
        rows = [row_view(s, quotes.at(s.symbol, now) if quotes is not None and s.state == OPEN else None, now,
                         ctx.trade_value, quotes.value_cr(s.symbol) if quotes is not None else None)
                for s in self.book.rows()] if self.book.day == ist_day(now) else []
        phase = phase_text(now, self.book) if ctx.feed != "none" else (
            "No live prices: log in to Upstox or Kite in Settings. The rules need the feed from 09:00.")
        spot = quotes.at(UNDERLYING, now) if quotes is not None else None
        return with_evidence({
                "type": "strategies", "now": now, "practice": False, "sample": False, "alerts": ctx.alerts,
                "day": day_hhmm(now)[:6], "session": is_session(ist_day(now)), "phase": phase,
                "feed": {"name": ctx.feed, "note": FEED_NOTE.get(ctx.feed, "No live feed: log in to a broker."),
                         "preopen_seen": self.book.preopen_seen},
                "news": news_view(ctx, now), "nifty": nifty_view(self.book.nifty),
                "market": market_view(self.book.market), "refs": refs_view(self.refs_for(ist_day(now)), ist_day(now)),
                "universe": ctx.universe, "costs": costs_view(ctx), "exit_note": EXIT_NOTE,
                "rules": [rule_view(r, ctx.trade_value) for r in RULES.values()], "rows": rows,
                "registered": registered_view(), "tally": tally_view(self.records),
                "history": history_view(self.records), "shadow": self.shadow_run.view(now)}, spot)


# ----- words ----------------------------------------------------------------------------------------------------
def _confidence(kind: str, sig: Signal, now: int, trade_value: float,
                turnover: Callable[[str], float | None] | None) -> str:
    """A new idea's grade, for its alert, as the tab grades it; "" for the other events."""
    if kind != "new":
        return ""
    return row_view(sig, None, now, trade_value, turnover(sig.symbol) if turnover else None)["grade"]["grade"]


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else f"{n} {many}"


def alert_title(kind: str, rule: str, sigs: Sequence[Signal]) -> str:
    n, name = len(sigs), RULES[rule].name
    single = sigs[0]
    what = f"{SIDE_WORD[single.side].upper()} {single.symbol}" if n == 1 else f"{n} ideas"
    return TITLE[kind].format(name=name, what=what, when="by 09:07", trades=_plural(n, "trade", "trades"),
                              ideas=_plural(n, "idea", "ideas"))


def why_text(sig: Signal) -> str:
    """Why the rule holds, in a line."""
    if sig.rule == "gap_fade":
        market = f"the market {sig.market_pct:+.1f}%" if sig.market_pct is not None else "the market not known"
        news = "no NSE filing overnight" if sig.checked else "filings not checked"
        return f"Gap {sig.gap_pct:+.1f}% with {market}, {news}"
    first = sig.filings[0] if sig.filings else None
    said = f"{first.subject[:70]} ({first.source}, {day_hhmm(first.at)})" if first else "a filing"
    nifty = (f"NIFTY {sig.nifty_pct:+.2f}% (sits out below {WEAK_OPEN_PCT:+.2f}%)" if sig.nifty_pct is not None
             else "NIFTY not known")
    return f"Results filed overnight: {said}; gap {sig.gap_pct:+.1f}%; {nifty}"


def event_line(kind: str, sig: Signal, trade_value: float, confidence: str = "") -> str:
    side, rule = SIDE_WORD[sig.side].upper(), RULES[sig.rule]
    exit_at = rule.exit
    if kind == "new":
        caveat = "" if sig.checked else f" Not counted: {sig.check_note}."
        graded = f" Confidence: {confidence}; the reasons are on the Trading ideas tab." if confidence else ""
        return (f"{side} {sig.symbol} at the auction price (indicative {sig.ref:,.2f}). {why_text(sig)}. Paper exit "
                f"at {exit_at}; no stop-loss; {rupees_plain(trade_value)} a trade.{caveat}{graded}")
    if kind == "late":
        return (f"{side} {sig.symbol}: {why_text(sig)}. First seen {hhmm(sig.seen)}, after its tested entry could "
                f"be had: paper traded as tested, shown apart from the reachable ones.")
    if kind == "entered":
        note = f" {sig.note}." if sig.note else ""
        return (f"{sig.symbol}: {side.lower()} at {sig.entry:,.2f} (gap {sig.gap_pct:+.1f}%). Paper exit at "
                f"{exit_at}.{note}")
    if kind in ("dropped", "missed"):
        return f"{sig.symbol}: {sig.note}."
    res = result_bps(sig, sig.exit)
    net = res[1] if res else 0.0
    return (f"{sig.symbol}: {side.lower()} {sig.entry:,.2f}, out {sig.exit:,.2f}: {net:+.0f} bps after costs "
            f"({rupees(net, trade_value)} on {rupees_plain(trade_value)}).")


def indian(amount: float) -> str:
    """A whole rupee amount in Indian grouping: 2,00,000 and 12,34,567 (the last three digits, then pairs)."""
    digits = f"{abs(round(amount)):d}"
    head, tail = digits[:-3], digits[-3:]
    pairs = []
    while head:
        pairs.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([*pairs, tail])


def rupees(bps: float | None, value: float) -> str:
    if bps is None:
        return "—"
    amount = bps / 1e4 * value
    return f"{'+' if amount >= 0 else '−'}₹{indian(amount)}"


def rupees_plain(value: float) -> str:
    return f"₹{indian(value)}"


def phase_text(now: int, book: StrategyBook) -> str:
    """What the rules are doing now, in a line."""
    if not is_session(ist_day(now)):
        return "No session today (a weekend or a fixed exchange holiday). The rules run from 09:00 on the next one."
    minute = ist_seconds_of_day(now) // 60
    if minute < PRE_OPEN_MIN:
        return ("Waiting for the pre-open at 09:00. Ideas come from 09:02; the auction price can be had by an order "
                "placed until 09:07.")
    if minute < ALERT_FROM_MIN:
        return "Pre-open: reading the first indicative prices (ideas from 09:02)."
    if minute < ORDERS_SHUT_MIN:
        return "Pre-open: orders are taken until 09:07. An idea below can still be entered at the auction price."
    if not book.locked and minute < NSE_CLOSE_MIN:
        return ("The pre-open stopped taking orders at 09:07; the auction's price comes out at about 09:08."
                if minute < AUCTION_MIN + 1 else "Waiting for the auction's prices.")
    if minute < NSE_OPEN_MIN:
        return f"Auction done: the day's {TOP_N} best of each rule opened at its price. Trading starts at 09:15."
    if minute < EXIT_MIN:
        return "Session open: each paper trade runs to its exit at the 15:14 close."
    if minute < NSE_CLOSE_MIN:
        return ("Exits taken at the 15:14 close. Keep the app running past 15:30: it records the 15:29 prices the "
                "next session's gaps are read from.")
    return "Session closed. Today's paper trades are in the tally below."


def news_view(ctx: Context, now: int) -> dict[str, Any]:
    start = prev_session_close(ist_day(now))
    end = day_start_utc(ist_day(now)) + ORDERS_SHUT_MIN * 60
    if ctx.news == "off":
        return {"state": "off", "note": "News is off: overnight filings cannot be checked. Gap fades are shown but "
                                        "not counted, and the results short cannot run. Turn it on in Settings, "
                                        "Events (news)."}
    if ctx.news == "no_nse":
        return {"state": "no_nse", "note": "The NSE filings source is off in Settings, Events (news): gap fades are "
                                           "not counted and the results short cannot run."}
    cov = ctx.covered
    if cov is None:
        return {"state": "none", "note": "No NSE filing read yet: today's gap fades cannot be counted."}
    if cov[0] > start:
        return {"state": "gap", "from": cov[0], "to": cov[1], "note": (
            f"The NSE filing record starts {day_hhmm(cov[0])}: the night from {day_hhmm(start)} is not fully covered, "
            "so today's gap fades are not counted. Keep the app running overnight.")}
    if now >= end and cov[1] < end:
        return {"state": "stale", "from": cov[0], "to": cov[1], "note": (
            f"The last good NSE filing read was at {day_hhmm(cov[1])}, before 09:07: today's gap fades are not "
            "counted.")}
    return {"state": "ok", "from": cov[0], "to": cov[1],
            "note": f"NSE filings read without a gap from {day_hhmm(cov[0])} to {day_hhmm(cov[1])}."}


def nifty_view(nifty: tuple[float | None, str | None]) -> dict[str, Any]:
    gap, src = nifty
    said = {"index": "NIFTY's own price", "members": "estimated from its members' prices"}.get(src or "", "")
    return {"gap_pct": gap, "source": src, "note": said}


def market_view(market: tuple[float | None, int]) -> dict[str, Any]:
    gap, n = market
    said = f"the median of {n} liquid stocks" if gap is not None else (
        f"needs {MIN_MARKET_STOCKS} liquid stocks priced; {n} so far" if n else "")
    return {"gap_pct": gap, "stocks": n, "note": said}


def costs_view(ctx: Context) -> dict[str, Any]:
    return {"instrument": ctx.instrument, "trade_value": ctx.trade_value,
            "round_trip_bps": paper_cost_bps(ctx.instrument, ctx.trade_value),
            "note": f"the broker's charges plus {SLIPPAGE_BPS:.0f} bps slippage a side, never less than the "
                    f"research's {RESEARCH_COST_BPS:.0f} bps"}


def refs_view(refs: CloseRefs | None, day: int) -> dict[str, Any]:
    """Whether today's gaps are read from the session before's 15:29 prices, as the research's were."""
    if refs is not None:
        return {"ok": True, "day": refs.day, "stocks": len(refs.prices),
                "note": f"Gaps are read from the last prices at 15:29 on {day_hhmm(day_start_utc(refs.day))[:6]} "
                        f"({len(refs.prices)} stocks), as in the research."}
    return {"ok": False, "day": None, "stocks": 0,
            "note": "The app did not record the last session's 15:29 prices (it was not running then): today's gaps "
                    "are read from the official close, so today's ideas are shown but not counted. Keep the app "
                    "running through 15:30."}


def rule_view(rule: Any, trade_value: float = TRADE_VALUE) -> dict[str, Any]:
    """A rule's card: its plain words, its trade for any stock, and its evidence and grade before today's fit."""
    return {"key": rule.key, "name": rule.name, "label": rule.label, "plain": rule.plain, "entry": rule.entry,
            "exit": rule.exit, "claim": rule.claim, "fingerprint": REGISTERED[rule.key],
            "how": rule_how(rule.key, rupees_plain(trade_value), TOP_N), "evidence": evidence(rule.key),
            "grade": grade(RESEARCH[rule.key], [])}


def registered_view() -> dict[str, Any]:
    """What the registered forward test counts, in a line, with the fingerprints it counts under."""
    first = day_hhmm(day_start_utc(REGISTERED_FROM) + NSE_OPEN_MIN * 60)[:6]
    return {"from_day": REGISTERED_FROM, "from": first, "doc": PROTOCOL_DOC, "fingerprints": dict(REGISTERED),
            "note": f"Counted from {first} 2026: only paper trades made under the registered settings (the F&O "
                    f"list priced, {RESEARCH_COST_BPS:.0f} bps a round trip) with every check made. A trade made "
                    "under other settings is listed apart and never counted."}


def row_view(sig: Signal, live: float | None, now: int, trade_value: float,
             value_cr: float | None = None) -> dict[str, Any]:
    """A row of the tab; ``live`` is the price now, for an open paper trade's running result; ``value_cr`` the stock's
    rupees crore traded the session before, for its fit against what was tested."""
    rule = RULES[sig.rule]
    res = result_bps(sig, sig.exit if sig.state == CLOSED else live if sig.state == OPEN else None)
    row = {
        "rule": sig.rule, "rule_name": rule.name, "symbol": sig.symbol, "side": SIDE_WORD[sig.side],
        "gap_pct": sig.gap_pct, "nifty_pct": sig.nifty_pct, "market_pct": sig.market_pct,
        "prev_close": sig.prev_close, "ref": sig.ref,
        "base_word": "15:29 price" if sig.base_1529 else "official close", "base_1529": sig.base_1529,
        "value_cr": value_cr,
        "state": sig.state, "state_word": STATE_WORD[sig.state], "early": sig.early, "checked": sig.checked,
        "check_note": sig.check_note, "note": sig.note, "seen": hhmm(sig.seen), "why": why_text(sig),
        "entry": sig.entry, "entry_time": hhmm(sig.entry_ts) if sig.entry_ts else None,
        "exit": sig.exit, "exit_time": hhmm(sig.exit_ts) if sig.exit_ts else None,
        "planned_exit": rule.exit, "price": live, "cost_bps": sig.cost_bps, "fingerprint": sig.fingerprint,
        "registered": bool(sig.fingerprint) and sig.fingerprint == REGISTERED[sig.rule],
        "result": None if res is None else {"gross_bps": res[0], "net_bps": res[1],
                                            "rupees": round(res[1] / 1e4 * trade_value), "live": sig.state == OPEN},
        "filings": [{"subject": f.subject, "time": day_hhmm(f.at), "source": f.source, "filing": f.filing,
                     "link": f.link} for f in sig.filings[:3]],
    }
    return with_fit(row, trade_value)


def with_fit(row: dict[str, Any], trade_value: float) -> dict[str, Any]:
    """The row with its trade in plain words, today's fit against what was tested, and its grade."""
    fit = registered_fit(row, RULE_TERMS[row["rule"]], MIN_VALUE_CR)
    return {**row, "how": row_how(row, rupees_plain(trade_value), trade_value), "fit": fit,
            "grade": grade(RESEARCH[row["rule"]], fit)}


def with_evidence(msg: dict[str, Any], spot: float | None) -> dict[str, Any]:
    """The tab's message with each rule's forward test so far, each shadow experiment's trade in plain words, fit,
    evidence and grade, and the grade's rule."""
    tallies = {t["rule"]: t for t in msg["tally"]}
    rules = [{**r, "forward": registered_forward(tallies.get(r["key"], {}), r["key"])} for r in msg["rules"]]
    shadow = msg.get("shadow") or {"experiments": []}
    experiments = []
    for e in shadow["experiments"]:
        fit = shadow_fit(e["key"], e.get("expiry_day"))
        experiments.append({**e, "how": shadow_how(e, spot), "fit": fit, "evidence": evidence(e["key"]),
                            "grade": grade(RESEARCH[e["key"]], fit), "forward": shadow_forward(e, e["key"])})
    return {**msg, "rules": rules, "shadow": {**shadow, "experiments": experiments}, "grade_rule": list(GRADE_RULE)}


def tally_view(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    counts = tally(records)
    out = []
    for key, rule in RULES.items():
        t = counts[key]
        missed = sum(1 for r in records if r.get("rule") == key and r.get("state") == MISSED
                     and standing(r) in ("counted", "unchecked"))
        out.append({"rule": key, "name": rule.name, "label": rule.label, "claim": rule.claim, **t,
                    "missed": missed})
    return out


def history_view(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = sorted(records, key=lambda r: (r.get("day", 0), r.get("entry_ts") or 0), reverse=True)[:HISTORY_SHOWN]
    return [{"rule": r["rule"], "name": RULES[r["rule"]].name, "symbol": r["symbol"],
             "day": day_hhmm(day_start_utc(int(r["day"])) + NSE_OPEN_MIN * 60)[:6],
             "side": SIDE_WORD.get(r["side"], ""),
             "entry": r.get("entry"), "exit": r.get("exit"), "net_bps": r.get("net_bps"), "state": r.get("state"),
             "checked": r.get("checked"), "early": r.get("early"), "note": r.get("note", ""),
             "standing": standing(r), "standing_word": STANDING_WORD[standing(r)],
             "fingerprint": r.get("settings_fingerprint") or ""}
            for r in rows if r.get("rule") in RULES]


def strategies_text(msg: dict[str, Any], limit: int = 3900) -> str:
    """The Trading ideas tab as one Telegram message."""
    head = "Trading ideas: two paper strategies (display and alerts, no orders)"
    if not msg.get("enabled", True):
        return f"{head}\nOff in Settings, Trading ideas."
    nifty, market = msg["nifty"], msg.get("market") or {}
    lines = [f"{head}\n{msg['day']}. {msg['phase']}"]
    if msg.get("sample"):
        lines.append("Practice: the rows are made up.")
    lines.append(f"Market gap {_pct(market.get('gap_pct'))} ({market.get('note') or 'not known yet'}); NIFTY gap "
                 f"{_pct(nifty['gap_pct'])} ({nifty['note'] or 'not known yet'}); {msg['universe']} stocks priced. "
                 f"{msg['news']['note']}")
    if msg.get("refs") and not msg["refs"]["ok"]:
        lines.append(msg["refs"]["note"])
    if msg.get("grade_rule"):
        lines.append("Confidence (High, Medium or Experimental) follows a fixed rule shown on the Trading ideas tab: "
                     "High needs both periods positive after costs, every check that applies passed (no result is "
                     "not a pass) and today inside what was tested; two or more failed checks make it Experimental.")
    for rule in msg["rules"]:
        rows = [r for r in msg["rows"] if r["rule"] == rule["key"]]
        g = rule.get("grade") or {}
        left_out = f", {g['na']} does not apply" if g.get("na") else ""
        level = (f", {g['grade']} confidence, {g['passed']} of {g['checks']} checks passed{left_out}"
                 if g.get("grade") else "")
        lines.append(f"\n{rule['name']}, {rule['label']}{level} (exit at {rule['exit']})")
        if not rows:
            lines.append(f"  nothing today. {rule.get('how', '')}".rstrip())
        for r in rows:
            res = r["result"]
            money = f", {res['net_bps']:+.0f} bps after costs{' so far' if res['live'] else ''}" if res else ""
            late = "" if r["early"] else ", seen late"
            counted = "" if r["checked"] else ", not counted"
            traded = r.get("grade") and r["state"] not in (DROPPED, MISSED)
            graded = f", {r['grade']['grade']} confidence" if traded else ""
            note = f". {r['note']}" if r["note"] and r["note"] not in r.get("how", "") else ""
            lines.append(f"  {r['side'].upper()} {r['symbol']}: {r['state_word'].lower()}{money}{late}{counted}"
                         f"{graded}. {r.get('how', '')} Why: {r['why']}{note}")
    if msg.get("exit_note"):
        lines.append(msg["exit_note"])  # the exit time and the brokers' square-off, before the long tallies
    lines.append(f"\nRegistered forward test (paper, after costs). {msg['registered']['note']}")
    for t in msg["tally"]:
        mean = f"mean {t['mean_bps']:+.0f} bps" if t["mean_bps"] is not None else "no mean yet"
        se = f" (± {t['se_bps']:.0f})" if t["se_bps"] is not None else ""
        apart = "".join(f"; {t[k]['n']} {word}" for k, word in (("changed", "under changed settings, apart"),
                                                                 ("before", "from before the test")) if t[k]["n"])
        lines.append(f"  {t['name']}: {t['n']} counted, {t['wins']} won, {mean}{se}{apart}; "
                     f"{backtest_text(msg['rules'], t)}")
    chain = msg.get("chain")  # short, so before the shadow bucket's long lines
    if chain:
        today = chain.get("today")
        size = f" Today's file: {size_text(today['size'])}, shared from the Trading ideas tab." if today else ""
        lines.append(f"\nNIFTY option-chain recorder: {chain['line']}{size}")
        if chain.get("stream"):
            lines.append(chain["stream"]["line"])
    shadow = msg.get("shadow") or {"experiments": []}
    if shadow["experiments"]:
        lines.append(f"\n{shadow['note']}")
    for e in shadow["experiments"]:
        level = (e.get("grade") or {}).get("grade", "")
        lines.append(f"  {e['name']}" + (f", {level}" if level else "") + f" ({e['instrument']}): next {e['window']}, "
                     f"for the {e['expiry']} expiry. " + (e["note"] or shadow_tally_text(e)))
        lines.extend(f"    Open since {o['since']}: {o['text']}" for o in e.get("open") or [])
        if e.get("how"):
            lines.append(f"    How: {e['how']}")
    lines.append(NOT_ADVICE)
    text = "\n".join(lines)
    if len(text) <= limit:
        return text
    return text[:limit - len(NOT_ADVICE) - 22].rsplit("\n", 1)[0] + f"\n... (more in the app)\n{NOT_ADVICE}"


def backtest_text(rules: Sequence[dict[str, Any]], t: dict[str, Any]) -> str:
    """The research's backtest for a tally line: each period's average after costs, else its claim in words."""
    rule = next((r for r in rules if r["key"] == t["rule"]), None)
    periods = (rule or {}).get("evidence", {}).get("periods")
    if not periods:
        return f"research: {t['claim']}"
    said = ", ".join(f"{p['net']} in {p['span']} ({p['label'].lower()})" for p in periods)
    return f"backtest {said}, after costs"


def size_text(size: int) -> str:
    """A file's size in words: "880 KB", "24.6 MB"."""
    return f"{size / 1e6:.1f} MB" if size >= 1e6 else f"{max(1, round(size / 1e3))} KB"


def shadow_tally_text(e: dict[str, Any]) -> str:
    """An experiment's own tally: trades, wins, the mean in rupees at last prices and at the quotes, at the
    backtest-equivalent fill (t+60s, where the research's backtest fills) and then at the faster fill (t+0)."""
    if not e.get("n"):
        text = "No paper trades yet."
    else:
        text = " ".join(look_text(t) for t in (e.get("t60") or {}, e) if t.get("n"))
    apart = [f"{e[k]} {word}" for k, word in (("skipped", "skipped"), ("missed", "missed")) if e.get(k)]
    return text + (f" Days without a trade: {', '.join(apart)}." if apart else "")


def look_text(t: dict[str, Any]) -> str:
    quotes = f", {inr(t['mean_net_quotes'])} at the bid and ask" if t.get("mean_net_quotes") is not None else ""
    trades = f"{t['n']} paper trade{'' if t['n'] == 1 else 's'}"
    return (f"At {t.get('label') or 'the faster fill (t+0)'}: {trades}, {t['wins']} won; mean {inr(t['mean_net'])} "
            f"after costs at last prices{quotes}; total {inr(t['total_net'])}.")


def inr(value: float | None) -> str:
    return "—" if value is None else f"{'-' if value < 0 else '+'}Rs {abs(value):,.0f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:+.1f}%"


# ----- practice ------------------------------------------------------------------------------------------------
def sample_message(now: int, ctx: Context) -> dict[str, Any]:
    """The practice feed has no pre-open, so the tab shows made-up rows to explain itself. Nothing is saved."""
    day = ist_day(now)
    at = day_start_utc(day)
    results = Filing("EXAMPLE-B", at - 5 * 3600, "Financial Result Updates", "results", "NSE filings", True)
    made_up = (
        Signal("results_short", "EXAMPLE-B", day, -1, 0.6, 0.1, 1200.0, 1207.2, (results,), True, "",
               at + 9 * 3600 + 120, True, state=CLOSED, entry=1207.2, entry_ts=at + AUCTION_MIN * 60, exit=1199.0,
               exit_ts=at + EXIT_MIN * 60, cost_bps=17.0, fingerprint=REGISTERED["results_short"]),
        Signal("results_short", "EXAMPLE-C", day, -1, -0.8, -0.3, 300.0, 297.6,
               (replace(results, symbol="EXAMPLE-C"),), True, "", at + 9 * 3600 + 180, True, state=DROPPED,
               note="made-up example: NIFTY opened -0.30% from its 15:29 price, below -0.09%, so the rule sat out"),
        Signal("gap_fade", "EXAMPLE-A", day, 1, -3.4, 0.1, 500.0, 483.0, (), True, "", at + 9 * 3600 + 120, True,
               state=OPEN, entry=483.0, entry_ts=at + AUCTION_MIN * 60, cost_bps=17.0, market_pct=-0.6,
               fingerprint=REGISTERED["gap_fade"]),
    )
    rows = [{**row_view(s, 486.5 if s.state == OPEN else None, now, ctx.trade_value), "made_up": True}
            for s in made_up]
    return with_evidence({
            "type": "strategies", "now": now, "practice": True, "sample": True, "alerts": ctx.alerts,
            "day": day_hhmm(now)[:6], "session": True,
            "phase": "Practice feed: it has no pre-open auction, so the rules do not run on it.",
            "feed": {"name": "sim", "note": "The practice feed has no pre-open auction.", "preopen_seen": False},
            "news": {"state": "sample", "note": "Practice: no filings are checked."},
            "nifty": {"gap_pct": 0.1, "source": None, "note": "made up"},
            "market": {"gap_pct": -0.6, "stocks": 0, "note": "made up"},
            "refs": {"ok": True, "day": None, "stocks": 0, "note": "Practice: made up."}, "universe": ctx.universe,
            "costs": costs_view(ctx), "exit_note": EXIT_NOTE,
            "rules": [rule_view(r, ctx.trade_value) for r in RULES.values()], "rows": rows,
            "registered": registered_view(), "tally": tally_view([]), "history": [],
            "shadow": ShadowRun(ShadowBook(None), None).view(now)}, None)


# ----- files -----------------------------------------------------------------------------------------------------
def _read_lines(path: Path) -> Iterable[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("rule") in RULES and isinstance(row.get("day"), int):
            yield row


def _read_refs(path: Path) -> CloseRefs | None:
    """The saved 15:29 prices, or None when there are none or the file is damaged."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("v") != SCHEMA:
            return None
        prices = {str(k): float(v) for k, v in saved["prices"].items() if float(v) > 0}
        values = {str(k): float(v) for k, v in saved["values"].items()}
        return CloseRefs(int(saved["day"]), prices, values)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
