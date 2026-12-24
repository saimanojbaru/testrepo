"""Three intraday strategies, run as paper trades: each day's candidates with the reason, the entry, the planned exit,
the running result after costs, and a forward tally per strategy. Display and alerts only: nothing here places an
order, and nothing here changes an alert, grade or plan of the zone setups, or their registered forward test.

The rules are the research chat's (another Claude session, 24 Dec 2026, on NSE minute data 2022-26 after its own
costs). This app has not re-run those backtests: it checks the rules live, as written below, and counts the results.

``gap_fade``      a stock whose pre-open auction price is 2% to 8% from yesterday's close (3% to 8% for a NIFTY 50
                  member), the same way as NIFTY's opening gap, with no NSE filing from the company between 15:30 the
                  session before and 09:00. Fade it at the auction price (buy a gap down, sell a gap up); exit 15:15.
``results_short`` a stock that filed quarterly results between 15:30 the session before and 09:00, whose auction
                  price is less than 2% from yesterday's close. Sell it at the auction price; exit 15:20 (the research
                  chat held to the close, but an intraday short is squared off by about 15:20).
``order_fade``    a stock whose open is more than 1 point (of %) above NIFTY's, after an order or contract win filed or
                  reported between 15:30 the session before and 09:15. Sell it at 09:16; exit 10:00.

The auction price can only be had by an order placed while the exchange takes pre-open orders (09:00 to 09:07): a
signal counts as reachable ("early") only when the app saw it on the indicative price before 09:07. Signals are
still kept when seen later, at the auction price, as the rule was tested; the tally shows both.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any, Protocol

from .config import AUCTION_MIN, NSE_CLOSE_MIN, NSE_OPEN_MIN, ORDERS_SHUT_MIN, PRE_OPEN_MIN
from .drivers import PriceBook, basket
from .indices import VIX
from .sectors import is_index
from .timeutil import day_start_utc, ist_day, ist_seconds_of_day

INDEX = "NIFTY"
GAP_MIN_PCT, GAP_MAX_PCT, LARGE_GAP_MIN_PCT = 2.0, 8.0, 3.0
RESULTS_GAP_MAX_PCT = 2.0
ORDER_AHEAD_PCT = 1.0
BAD_PRINT_PCT = 20.0               # past NSE's widest price band: a bad print, not a gap
ALERT_FROM_MIN = PRE_OPEN_MIN + 2   # 09:02: the first two minutes' indicative prices swing on few orders
LOCK_MIN = AUCTION_MIN + 1          # 09:09: the auction's prices are out
LOCK_LATEST_MIN = NSE_OPEN_MIN + 5  # without NIFTY's open by 09:20, decide with what there is
ORDER_ENTRY_MIN = NSE_OPEN_MIN + 1  # 09:16
MIN_INDEX_COVER = 0.6               # NIFTY's gap from its members needs this much of its weight priced
FILINGS_TO = {"gap_fade": PRE_OPEN_MIN, "results_short": PRE_OPEN_MIN, "order_fade": NSE_OPEN_MIN}
# Exchange holidays on fixed dates (Republic Day, Ambedkar Jayanti, Maharashtra Day, Independence Day, Gandhi
# Jayanti, Christmas). Festival holidays move every year and are not known here.
FIXED_HOLIDAYS = frozenset({(1, 26), (4, 14), (5, 1), (8, 15), (10, 2), (12, 25)})
_NIFTY = basket(INDEX)
WEIGHTS: dict[str, float] = {m.symbol: m.share for m in _NIFTY.members} if _NIFTY else {}

WATCH, DROPPED, OPEN, CLOSED, MISSED = "watch", "dropped", "open", "closed", "missed"
AUCTION_RULES = ("gap_fade", "results_short")


@dataclass(frozen=True, slots=True)
class Rule:
    key: str
    name: str
    plain: str          # the rule in plain words
    entry: str          # where it is entered
    exit_min: int       # minute of the day (Indian time) it is exited
    claim: str          # what the research chat measured, in its words


RULES: dict[str, Rule] = {r.key: r for r in (
    Rule("gap_fade", "Auction gap fade",
         "A stock opens 2-8% away from yesterday's close (3-8% for a NIFTY 50 stock), the same way as NIFTY, with no "
         "NSE filing from the company overnight. Bet on part of the gap closing: buy a gap down, sell a gap up.",
         "the pre-open auction price (an order placed 09:00-09:07)", 15 * 60 + 15,
         "+47 bps a trade after costs in 2022-24, +55 in 2025-26; entering at 09:15 instead lost most of it"),
    Rule("results_short", "Results-day short",
         "A stock filed its quarterly results overnight and opens less than 2% from yesterday's close. Sell it at "
         "the open and buy back before the close.",
         "the pre-open auction price (an order placed 09:00-09:07)", 15 * 60 + 20,
         "+45 bps a trade after costs in 2024, +56 in 2025-26; needs an intraday short or the stock future"),
    Rule("order_fade", "Order-win fade",
         "A stock opens more than 1% ahead of NIFTY after an order or contract win filed or reported overnight. Sell "
         "the jump at 09:16 and buy back about 45 minutes later.",
         "the price at 09:16", 10 * 60,
         "+31 to +46 bps a trade after costs over 51 trades"),
)}


@dataclass(frozen=True, slots=True)
class Filing:
    symbol: str
    at: int          # the source's own time (epoch seconds)
    subject: str     # a filing's subject or a report's headline
    kind: str        # "results", "order" or "other" (``newsimpact.event_kind``)
    source: str      # "NSE filings" or the outlet
    filing: bool     # an exchange filing (True) or a news report
    link: str = ""


class Filings:
    """The night's filings and reports, and the span over which the app's NSE filing record has no gap."""

    def __init__(self, items: Iterable[Filing], covered: tuple[int, int] | None) -> None:
        self.items = tuple(items)
        self.covered = covered
        self._by_symbol: dict[str, list[Filing]] = {}
        for f in self.items:
            self._by_symbol.setdefault(f.symbol, []).append(f)

    def of(self, symbol: str, start: int, end: int) -> list[Filing]:
        return [f for f in self._by_symbol.get(symbol, ()) if start <= f.at < end]

    def complete(self, start: int, end: int) -> bool:
        return self.covered is not None and self.covered[0] <= start and self.covered[1] >= end


class Quotes(Protocol):
    """The prices the rules read (``BookQuotes`` serves them from the feed's price book)."""

    def stocks(self) -> Iterable[str]: ...
    def prev_close(self, symbol: str) -> float | None: ...
    def indicative(self, symbol: str, now: int) -> float | None: ...
    def opening(self, symbol: str, now: int) -> float | None: ...
    def at(self, symbol: str, ts: int) -> float | None: ...


class BookQuotes:
    def __init__(self, book: PriceBook) -> None:
        self.book = book

    def stocks(self) -> list[str]:
        return [s for s in self.book.last if not is_index(s) and s != VIX.symbol]

    def prev_close(self, symbol: str) -> float | None:
        return self.book.prev.get(symbol)

    def indicative(self, symbol: str, now: int) -> float | None:
        seen = self.book.indicative(symbol)
        return seen[0] if seen is not None and ist_day(seen[1]) == ist_day(now) else None

    def opening(self, symbol: str, now: int) -> float | None:
        seen = self.book.opening(symbol)
        return seen[0] if seen is not None and ist_day(seen[1]) == ist_day(now) else None

    def at(self, symbol: str, ts: int) -> float | None:
        return self.book.at(symbol, ts)


@dataclass(frozen=True, slots=True)
class Signal:
    rule: str
    symbol: str
    day: int
    side: int                    # +1 buy, -1 sell
    gap_pct: float               # the stock's gap from yesterday's close, %, at the last check
    nifty_pct: float | None      # NIFTY's, %
    prev_close: float
    ref: float                   # the price the gap was read from: indicative, or the auction's
    filings: tuple[Filing, ...]  # behind a results short or an order fade
    checked: bool                # every check the rule needs could be made (the filing record covered the night)
    check_note: str              # why not
    seen: int                    # when the app first saw the rule hold
    early: bool                  # seen while the tested entry could still be had
    state: str = WATCH
    alerted: bool = False
    entry: float | None = None
    entry_ts: int | None = None
    exit: float | None = None
    exit_ts: int | None = None
    cost_bps: float = 0.0
    note: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return self.rule, self.symbol


def pct(price: float, base: float) -> float:
    return (price / base - 1) * 100


def is_session(day: int) -> bool:
    """A weekday that is not a fixed-date exchange holiday (``day`` counts days from 1 Jan 1970)."""
    when = date(1970, 1, 1) + timedelta(days=day)
    return when.weekday() < 5 and (when.month, when.day) not in FIXED_HOLIDAYS


def prev_session_close(day: int) -> int:
    """15:30 on the last session before ``day``."""
    before = day - 1
    while not is_session(before):
        before -= 1
    return day_start_utc(before) + NSE_CLOSE_MIN * 60


def gap_side(gap: float, nifty: float | None, large: bool) -> int | None:
    """The gap fade's side, or None: 2-8% (3-8% large), the same way as a NIFTY gap that is not flat."""
    low = LARGE_GAP_MIN_PCT if large else GAP_MIN_PCT
    if nifty is None or nifty == 0 or not low <= abs(gap) <= GAP_MAX_PCT or (gap > 0) != (nifty > 0):
        return None
    return -1 if gap > 0 else 1


def result_bps(sig: Signal, price: float | None) -> tuple[float, float] | None:
    """(before costs, after costs) in bps of the position, at ``price``."""
    if sig.entry is None or price is None:
        return None
    gross = sig.side * (price / sig.entry - 1) * 1e4
    return round(gross, 1), round(gross - sig.cost_bps, 1)


def gap_of(quotes: Quotes, symbol: str, price: float | None) -> float | None:
    prev = quotes.prev_close(symbol)
    if price is None or not prev or price <= 0:
        return None
    gap = pct(price, prev)
    return round(gap, 2) if abs(gap) <= BAD_PRINT_PCT else None


def index_gap(quotes: Quotes, price: Callable[[str], float | None],
              weights: dict[str, float]) -> tuple[float | None, str | None]:
    """NIFTY's gap: its own price when the feed sends one, else its members' gaps weighted by their share of the
    index (when they cover enough of it). The second value says which ("index", "members" or None)."""
    own = gap_of(quotes, INDEX, price(INDEX))
    if own is not None:
        return own, "index"
    total = covered = 0.0
    for symbol, share in weights.items():
        gap = gap_of(quotes, symbol, price(symbol))
        if gap is not None:
            total += share * gap
            covered += share
    weight = sum(weights.values())
    if not weight or not covered or covered / weight < MIN_INDEX_COVER:
        return None, None
    return round(total / covered, 2), "members"


def coverage_gap(covered: tuple[int, int] | None, start: int, end: int) -> str:
    """Why the NSE filing record cannot vouch for the night from ``start`` to ``end``."""
    if covered is None:
        return "the app has no NSE filing record for the night"
    if covered[0] > start:
        return f"the app's NSE filing record does not cover the whole night (it starts {day_hhmm(covered[0])})"
    return f"the app's NSE filing record does not reach {hhmm(end)} (last read {day_hhmm(covered[1])})"


def hhmm(ts: int | None) -> str:
    if ts is None:
        return "--:--"
    sec = ist_seconds_of_day(ts)
    return f"{sec // 3600:02d}:{sec // 60 % 60:02d}"


def day_hhmm(ts: int) -> str:
    return (date(1970, 1, 1) + timedelta(days=ist_day(ts))).strftime("%d %b ") + hhmm(ts)


class StrategyBook:
    """Today's signals, moved along by ``step`` about once a second. ``step`` returns what happened, as (kind,
    signal): "new" a candidate seen while its tested entry can still be had (the one worth a buzz), "late" one first
    seen after that, "entered" and "dropped" a pre-open candidate at the auction's price, "closed" at its exit,
    "missed" when the app had no price to enter or exit with."""

    def __init__(self, cost_bps: Callable[[float], float], weights: dict[str, float] | None = None) -> None:
        self.cost_bps = cost_bps
        self.weights = WEIGHTS if weights is None else weights
        self.large = frozenset(self.weights)
        self.day: int | None = None
        self.signals: dict[tuple[str, str], Signal] = {}
        self.locked = False         # the auction rules were decided on the day's opening prices
        self.orders_done = False    # the order fade's candidates are final for the day
        self.preopen_seen = False   # the feed sent pre-open (indicative) prices today
        self.nifty: tuple[float | None, str | None] = (None, None)  # NIFTY's gap and where it came from
        self.events: list[tuple[str, Signal]] = []

    # ----- the day ------------------------------------------------------------------------------------------
    def step(self, now: int, quotes: Quotes, filings: Filings | None) -> list[tuple[str, Signal]]:
        day, minute = ist_day(now), ist_seconds_of_day(now) // 60
        self.events = []
        if day != self.day:
            self._roll(day, quotes)
        if not is_session(day):
            return self.events
        if PRE_OPEN_MIN <= minute < AUCTION_MIN:
            self._pre_open(now, quotes, filings)
        if not self.locked and LOCK_MIN <= minute < NSE_CLOSE_MIN and self._auction_out(quotes, now, minute):
            self._lock(now, quotes, filings)
        if self.locked and not self.orders_done:
            self._read_orders(now, quotes, filings)
        if minute >= ORDER_ENTRY_MIN:
            self._enter_orders(quotes)
        self._exits(now, quotes)
        return self.events

    def _roll(self, day: int, quotes: Quotes) -> None:
        if self.day is not None:  # a day the app left before its exits: take them now, or count them missed
            self._exits(day_start_utc(self.day) + 86_400, quotes)
        self.day, self.signals, self.locked, self.orders_done = day, {}, False, False
        self.preopen_seen, self.nifty = False, (None, None)

    def window(self, rule: str) -> tuple[int, int]:
        assert self.day is not None
        return prev_session_close(self.day), day_start_utc(self.day) + FILINGS_TO[rule] * 60

    def _auction_out(self, quotes: Quotes, now: int, minute: int) -> bool:
        return (minute >= LOCK_LATEST_MIN or quotes.opening(INDEX, now) is not None
                or index_gap(quotes, lambda s: quotes.opening(s, now), self.weights)[0] is not None)

    # ----- the auction rules: gap fade and results short ----------------------------------------------------------
    def _pre_open(self, now: int, quotes: Quotes, filings: Filings | None) -> None:
        minute = ist_seconds_of_day(now) // 60
        self.nifty = index_gap(quotes, lambda s: quotes.indicative(s, now), self.weights)
        early = minute < ORDERS_SHUT_MIN
        for symbol in quotes.stocks():
            price = quotes.indicative(symbol, now)
            gap = gap_of(quotes, symbol, price)
            if gap is None or price is None:
                continue
            self.preopen_seen = True
            for rule in AUCTION_RULES:
                self._pre_open_rule(rule, symbol, price, gap, now, early, filings, quotes.prev_close(symbol) or 0.0)
        if minute >= ALERT_FROM_MIN:
            for sig in list(self.signals.values()):
                if sig.state == WATCH and not sig.alerted:
                    self._emit("new" if sig.early and early else "late", replace(sig, alerted=True))

    def _pre_open_rule(self, rule: str, symbol: str, price: float, gap: float, now: int, early: bool,
                       filings: Filings | None, prev_close: float) -> None:
        key = (rule, symbol)
        old = self.signals.get(key)
        found = self._auction_rule(rule, symbol, gap, self.nifty[0], filings)
        if found is None:
            if old is not None and old.state == WATCH:
                self.signals[key] = replace(old, state=DROPPED, gap_pct=gap, nifty_pct=self.nifty[0], ref=price,
                                            note=f"indicative gap {gap:+.1f}%: outside the rule for now")
            return
        side, filed, checked, note = found
        if old is None:
            self.signals[key] = Signal(rule, symbol, self.day or ist_day(now), side, gap, self.nifty[0], prev_close,
                                       price, filed, checked, note, now, early)
        else:
            self.signals[key] = replace(old, state=WATCH, side=side, gap_pct=gap, nifty_pct=self.nifty[0], ref=price,
                                        filings=filed, checked=checked, check_note=note, note="")

    def _auction_rule(self, rule: str, symbol: str, gap: float, nifty: float | None,
                      filings: Filings | None) -> tuple[int, tuple[Filing, ...], bool, str] | None:
        """(side, the filings behind it, whether every check could be made, why not) when the rule holds."""
        start, end = self.window(rule)
        if rule == "gap_fade":
            side = gap_side(gap, nifty, symbol in self.large)
            if side is None:
                return None
            if filings is None:
                return side, (), False, "news is off: the app could not check for overnight filings"
            if any(f.filing for f in filings.of(symbol, start, end)):
                return None
            if not filings.complete(start, end):
                return side, (), False, coverage_gap(filings.covered, start, end)
            return side, (), True, ""
        if abs(gap) >= RESULTS_GAP_MAX_PCT or filings is None:
            return None
        found = tuple(f for f in filings.of(symbol, start, end) if f.filing and f.kind == "results")
        return (-1, found, True, "") if found else None

    def _lock(self, now: int, quotes: Quotes, filings: Filings | None) -> None:
        """Once the auction's prices are out, the rules are decided on them and the paper trades entered."""
        assert self.day is not None
        self.locked = True
        self.nifty = index_gap(quotes, lambda s: quotes.opening(s, now), self.weights)
        entry_ts = day_start_utc(self.day) + AUCTION_MIN * 60
        for key, sig in list(self.signals.items()):  # pre-open candidates that never reached a price
            if sig.state in (WATCH, DROPPED) and quotes.opening(sig.symbol, now) is None:
                self._settle(key, sig, "no auction price seen")
        for symbol in quotes.stocks():
            price = quotes.opening(symbol, now)
            gap = gap_of(quotes, symbol, price)
            if gap is None or price is None:
                continue
            for rule in AUCTION_RULES:
                key = (rule, symbol)
                old = self.signals.get(key)
                found = self._auction_rule(rule, symbol, gap, self.nifty[0], filings)
                if found is None:
                    if old is not None:
                        self._settle(key, old, f"auction gap {gap:+.1f}%: outside the rule, not traded")
                    continue
                side, filed, checked, note = found
                base = old if old is not None else Signal(rule, symbol, self.day, side, gap, self.nifty[0],
                                                          quotes.prev_close(symbol) or 0.0, price, filed, checked,
                                                          note, now, False)
                sig = replace(base, side=side, gap_pct=gap, nifty_pct=self.nifty[0], ref=price, filings=filed,
                              checked=checked, check_note=note, state=OPEN, entry=price, entry_ts=entry_ts,
                              cost_bps=self.cost_bps(price), note="", alerted=True)
                self._emit("entered" if old is not None and old.alerted else "late", sig)

    def _settle(self, key: tuple[str, str], sig: Signal, why: str) -> None:
        """A pre-open candidate the auction did not confirm: shown, never counted."""
        dropped = replace(sig, state=DROPPED, note=why)
        if sig.alerted:
            self._emit("dropped", dropped)
        else:
            self.signals[key] = dropped

    # ----- the order fade ---------------------------------------------------------------------------------------
    def _read_orders(self, now: int, quotes: Quotes, filings: Filings | None) -> None:
        """From the auction to 09:16: stocks that opened well ahead of NIFTY after an order win filed or reported."""
        assert self.day is not None
        early = ist_seconds_of_day(now) // 60 < ORDER_ENTRY_MIN
        self.orders_done = not early
        nifty = self.nifty[0]
        if filings is None or nifty is None:
            return
        start, end = self.window("order_fade")
        for symbol in quotes.stocks():
            if ("order_fade", symbol) in self.signals:
                continue
            wins = tuple(f for f in filings.of(symbol, start, end) if f.kind == "order")
            price = quotes.opening(symbol, now)
            gap = gap_of(quotes, symbol, price)
            if not wins or gap is None or price is None or gap - nifty <= ORDER_AHEAD_PCT:
                continue
            self._emit("new" if early else "late", Signal(
                "order_fade", symbol, self.day, -1, gap, nifty, quotes.prev_close(symbol) or 0.0, price, wins, True,
                "", now, early, alerted=True))

    def _enter_orders(self, quotes: Quotes) -> None:
        assert self.day is not None
        entry_ts = day_start_utc(self.day) + ORDER_ENTRY_MIN * 60
        for sig in list(self.signals.values()):
            if sig.rule != "order_fade" or sig.state != WATCH:
                continue
            price = quotes.at(sig.symbol, entry_ts - 1)
            if price is None:
                self._emit("missed", replace(sig, state=MISSED, note="no price at 09:16 (the app was not running)"))
                continue
            self._emit("entered", replace(sig, state=OPEN, entry=price, entry_ts=entry_ts,
                                          cost_bps=self.cost_bps(price)))

    # ----- exits --------------------------------------------------------------------------------------------------
    def _exits(self, now: int, quotes: Quotes) -> None:
        for sig in list(self.signals.values()):
            if sig.state != OPEN:
                continue
            exit_ts = day_start_utc(sig.day) + RULES[sig.rule].exit_min * 60
            if now < exit_ts:
                continue
            price = quotes.at(sig.symbol, exit_ts - 1)
            if price is None:
                self._emit("missed", replace(sig, state=MISSED,
                                             note=f"no price at {hhmm(exit_ts)}: the app was not running then"))
                continue
            self._emit("closed", replace(sig, state=CLOSED, exit=price, exit_ts=exit_ts))

    def _emit(self, kind: str, sig: Signal) -> None:
        self.signals[sig.key] = sig
        self.events.append((kind, sig))

    def rows(self) -> list[Signal]:
        order = {r: i for i, r in enumerate(RULES)}
        return sorted(self.signals.values(), key=lambda s: (order[s.rule], s.state == DROPPED, -abs(s.gap_pct)))


# ----- records and the forward tally ---------------------------------------------------------------------------
def record(sig: Signal) -> dict[str, Any]:
    """A finished paper trade, as stored (one JSON line each)."""
    res = result_bps(sig, sig.exit)
    return {"rule": sig.rule, "symbol": sig.symbol, "day": sig.day, "side": sig.side, "gap_pct": sig.gap_pct,
            "nifty_pct": sig.nifty_pct, "entry": sig.entry, "entry_ts": sig.entry_ts, "exit": sig.exit,
            "exit_ts": sig.exit_ts, "cost_bps": round(sig.cost_bps, 1), "gross_bps": res[0] if res else None,
            "net_bps": res[1] if res else None, "checked": sig.checked, "early": sig.early, "seen": sig.seen,
            "filings": [f.subject for f in sig.filings][:3]}


def tally(records: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per rule, over finished paper trades whose checks could all be made: count, wins, mean after costs (bps) with
    its standard error, and the same for those seen early enough to enter as tested."""
    out: dict[str, dict[str, Any]] = {}
    for key in RULES:
        rows = [r for r in records if r.get("rule") == key and r.get("net_bps") is not None]
        counted = [float(r["net_bps"]) for r in rows if r.get("checked")]
        early = [float(r["net_bps"]) for r in rows if r.get("checked") and r.get("early")]
        out[key] = {"n": len(counted), "wins": sum(1 for x in counted if x > 0), **mean_se(counted),
                    "early": {"n": len(early), **mean_se(early)}, "uncounted": len(rows) - len(counted),
                    "total_bps": round(sum(counted), 1)}
    return out


def mean_se(xs: Sequence[float]) -> dict[str, float | None]:
    if not xs:
        return {"mean_bps": None, "se_bps": None}
    mean = sum(xs) / len(xs)
    if len(xs) < 2:
        return {"mean_bps": round(mean, 1), "se_bps": None}
    var = sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)
    return {"mean_bps": round(mean, 1), "se_bps": round(math.sqrt(var / len(xs)), 1)}
