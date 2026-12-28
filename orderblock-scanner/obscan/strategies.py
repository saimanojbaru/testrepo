"""Two intraday strategies at the open, run as paper trades: each day's candidates with the reason, the entry, the
planned exit, the running result after costs, and a forward tally per strategy. Display and alerts only: nothing here
places an order, and nothing here changes an alert, grade or plan of the zone setups, or their registered forward test.

The rules are the research chat's (another Claude session, 24-28 Dec 2026, on NSE minute data 2022-26 after its own
costs): its S2_G and S1b, as chosen on 28 Dec 2026. This app has not re-run those backtests: it checks the rules
live, as written below, and counts the results in its own registered forward test (``docs/signals-forward-test.md``).

Every gap is read from the last traded price at 15:29 the session before (the stock's and NIFTY's), not from the
official close (the 15:00-15:30 average), as the research did. The app records those prices when it runs through
15:29; the day after one it missed, the official close stands in, and that day's ideas are shown but not counted.

``results_short`` (S2_G, the main signal) a liquid F&O stock that filed "Financial Result Updates" or "Integrated
                  Filing- Financial" with NSE between 15:30 the session before and 09:07, whose auction price is less
                  than 2% from its 15:29 price. Sell it at the auction price; buy back at the 15:14 close. The
                  day's 5 most traded. The weak-open filter: on a day NIFTY opens more than 0.09% below its own 15:29
                  price, the rule sits out. The research offered "halve the size or skip"; the app registers the skip,
                  so every counted trade weighs the same.
``gap_fade``      (S1b) a liquid F&O stock whose auction price is 2% to 8% below its 15:29 price (3% to 8% for a NIFTY
                  50 member) while the market opens down too (the median gap of the liquid stocks), with no NSE filing
                  from the company (a fund's NAV aside) between 15:30 the session before and 09:07. Buy it at the
                  auction price; sell at the 15:14 close. The day's 5 largest gaps. Gap-ups are not sold: in the
                  research's test the short side made about nothing, and ETFs' stale opening prices had made much of
                  the rest, so the rule reads stocks only (the F&O list holds no ETF and no BE-series stock).

Both exit at the 15:14 close (the last traded price before 15:15), ahead of the brokers' square-off of intraday (MIS)
positions, published from 15:15 to 15:26 by broker and segment. The research first tested the 15:00-15:30 VWAP; its
rerun put the 15:14 close within 2 bps of it, and the registration was amended to the close before any session was
counted.

Liquid here: an NSE F&O stock, priced at least Rs 50 at 15:29, with at least Rs 50 crore traded the session before
when the app saw it, and no split or bonus entered for the day in Settings. The research asked for a 20-day median of
Rs 50 crore and 60 days listed over every NSE stock; the app reads the F&O list (all long listed and far above that).

The auction price can only be had by an order placed while the exchange takes pre-open orders (09:00 to 09:07): a
signal counts as reachable ("early") only when the app saw it on the indicative price before 09:07. Signals are
still kept when seen later, at the auction price, as the rule was tested; the tally shows both.

Every paper trade carries the fingerprint of the settings it was made under (``fingerprint``): the rule's parameters,
whether the F&O list was priced, and the costs taken off. The tally counts only trades whose fingerprint is the
registered one (``REGISTERED``), from the first registered session (``REGISTERED_FROM``); trades made under changed
settings are listed apart, never counted. The shadow bucket (``obscan.shadow``) is kept apart from all of this.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any, Protocol

from .calendar import is_session, prev_session_close
from .config import AUCTION_MIN, NSE_CLOSE_MIN, NSE_OPEN_MIN, ORDERS_SHUT_MIN, PRE_OPEN_MIN
from .drivers import PriceBook, basket
from .indices import VIX
from .sectors import is_index
from .timeutil import day_start_utc, ist_day, ist_seconds_of_day

INDEX = "NIFTY"
GAP_MIN_PCT, GAP_MAX_PCT, LARGE_GAP_MIN_PCT = 2.0, 8.0, 3.0
RESULTS_GAP_MAX_PCT = 2.0
WEAK_OPEN_PCT = -0.09              # the results short sits out a day NIFTY opens below this, from its 15:29 price (%)
BAD_PRINT_PCT = 20.0               # past NSE's widest price band: a bad print, not a gap
TOP_N = 5                          # the research traded the day's 5 largest gaps, and the 5 most traded results stocks
MIN_PRICE = 50.0                   # rupees at 15:29: the research's liquid stocks
MIN_VALUE_CR = 50.0                # rupees crore traded (the research: a 20-day median; here the session before)
MIN_MARKET_STOCKS = 20             # the market's gap is a median of at least this many liquid stocks
RESEARCH_COST_BPS = 17.0           # the research's round trip, which the paper trades never go under
ALERT_FROM_MIN = PRE_OPEN_MIN + 2   # 09:02: the first two minutes' indicative prices swing on few orders
LOCK_MIN = AUCTION_MIN + 1          # 09:09: the auction's prices are out
LOCK_LATEST_MIN = NSE_OPEN_MIN + 5  # without the market's open by 09:20, decide with what there is
EXIT_MIN = 15 * 60 + 15             # 15:15: both rules exit at the 15:14 close, the last price before then
MIN_INDEX_COVER = 0.6               # NIFTY's gap from its members needs this much of its weight priced
FILINGS_TO = {"results_short": ORDERS_SHUT_MIN, "gap_fade": ORDERS_SHUT_MIN}
NAV_FILING = re.compile(r"\bNAV\b|net asset value", re.IGNORECASE)
RESULTS_FILING = re.compile(r"financial results? updates?|integrated filing\W*financial", re.IGNORECASE)
RANK_WORD = {"gap_fade": "largest gaps", "results_short": "most traded (rupees the session before)"}
REGISTERED_FROM = (date(2026, 12, 29) - date(1970, 1, 1)).days  # the first session the forward test counts
_NIFTY = basket(INDEX)
WEIGHTS: dict[str, float] = {m.symbol: m.share for m in _NIFTY.members} if _NIFTY else {}

WATCH, DROPPED, OPEN, CLOSED, MISSED = "watch", "dropped", "open", "closed", "missed"
AUCTION_RULES = ("results_short", "gap_fade")


@dataclass(frozen=True, slots=True)
class Rule:
    key: str
    name: str
    label: str          # what the research found it to be: "works (backtest)" or "paper-trade"
    plain: str          # the rule in plain words
    entry: str          # where it is entered
    exit: str           # where it is exited
    exit_min: int       # minute of the day (Indian time) the exit is known, and taken
    claim: str          # what the research chat measured, in its words


RULES: dict[str, Rule] = {r.key: r for r in (
    Rule("results_short", "Results-day short", "works (backtest)",
         "A liquid F&O stock filed its results with NSE overnight (Financial Result Updates or Integrated Filing- "
         "Financial) and opens less than 2% from its last price at 15:29 the session before. Sell it at the open and "
         "buy it back before the close. The weak-open filter: on a day NIFTY opens more than 0.09% below its "
         "own 15:29 price, sit out. The day's 5 most traded only. Buy it back at the 15:14 close.",
         "the pre-open auction price (an order placed 09:00-09:07)", "the 15:14 close", EXIT_MIN,
         "+74 bps a trade after costs in training and +68 in the test period (455 test trades) with the weak-open "
         "filter, against +42 and +56 without it; needs an intraday short or the stock future"),
    Rule("gap_fade", "Gap-down rebound buy", "paper-trade",
         "A liquid F&O stock opens 2-8% below its last price at 15:29 the session before (3-8% for a NIFTY 50 "
         "stock) while the market opens down too (the median stock's gap), with no NSE filing from the company "
         "overnight. Buy it at the open, betting on part of the gap closing, and sell at the 15:14 close. Gap-ups "
         "are not sold. The day's 5 largest gaps only.",
         "the pre-open auction price (an order placed 09:00-09:07)", "the 15:14 close", EXIT_MIN,
         "on stocks: +40 bps a trade after costs in training and +20 in the test period; the short side made about "
         "0 in the test, and ETFs' stale opening prices had made 36% of the earlier result"),
)}


def rule_params(rule: str, min_market: int = MIN_MARKET_STOCKS) -> dict[str, Any]:
    """Every number and word a rule's trades depend on: a change to any of them changes the trades' fingerprint."""
    common = {"base": "last traded price at 15:29 the session before", "universe": "NSE F&O stocks",
              "liquid": [MIN_PRICE, MIN_VALUE_CR], "bad_print_pct": BAD_PRINT_PCT, "top_n": TOP_N,
              "entry": "pre-open auction", "filings": ["NSE", "15:30 the session before", FILINGS_TO[rule]],
              "exit": ["last traded price", "15:14", EXIT_MIN]}
    if rule == "results_short":
        return {**common, "side": "sell", "gap_max_pct": RESULTS_GAP_MAX_PCT, "filing": RESULTS_FILING.pattern,
                "weak_open": [WEAK_OPEN_PCT, "skip", "NIFTY from its 15:29 price", MIN_INDEX_COVER],
                "rank": "value traded the session before"}
    return {**common, "side": "buy", "gap_pct": [GAP_MIN_PCT, GAP_MAX_PCT], "large_gap_min_pct": LARGE_GAP_MIN_PCT,
            "large": "NIFTY 50 members", "market": ["median gap of the liquid stocks, down too", min_market],
            "no_filing": ["any NSE filing", NAV_FILING.pattern], "rank": "largest gap"}


def fingerprint(rule: str, cost_bps: float, fno: bool = True, min_market: int = MIN_MARKET_STOCKS) -> str:
    """The settings a paper trade was made under, as 12 hex digits: the rule's parameters, whether the F&O list was
    priced (Settings, Trading ideas) and the round trip it paid."""
    spec = {"rule": rule, "params": rule_params(rule, min_market), "fno": fno, "cost_bps": round(cost_bps, 1)}
    return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


REGISTERED: dict[str, str] = {rule: fingerprint(rule, RESEARCH_COST_BPS) for rule in RULES}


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
    def prev_close(self, symbol: str) -> float | None: ...  # the gap's base: the 15:29 price, else the official close
    def ref_1529(self, symbol: str) -> bool: ...  # whether ``prev_close`` is the last traded price at 15:29
    def value_cr(self, symbol: str) -> float | None: ...  # rupees crore traded the session before, when seen
    def indicative(self, symbol: str, now: int) -> float | None: ...
    def opening(self, symbol: str, now: int) -> float | None: ...
    def at(self, symbol: str, ts: int) -> float | None: ...  # the last price in ``ts``'s minute or before it


@dataclass(frozen=True, slots=True)
class CloseRefs:
    """A session's last traded price before 15:30 for each stock the feed priced (the research's base for the next
    session's gaps), and the rupees crore each had traded by then."""

    day: int
    prices: dict[str, float]
    values: dict[str, float]


class BookQuotes:
    """The feed's price book, with the session before's 15:29 prices (``refs``) as the gaps' base where the app
    recorded them; ``skip`` leaves out stocks with a split or bonus today."""

    def __init__(self, book: PriceBook, refs: CloseRefs | None = None, skip: Iterable[str] = ()) -> None:
        self.book = book
        self.refs = refs
        self.skip = frozenset(skip)

    def stocks(self) -> list[str]:
        return [s for s in self.book.last if not is_index(s) and s != VIX.symbol and s not in self.skip]

    def prev_close(self, symbol: str) -> float | None:
        if self.refs is not None and symbol in self.refs.prices:
            return self.refs.prices[symbol]
        return self.book.prev.get(symbol)

    def ref_1529(self, symbol: str) -> bool:
        return self.refs is not None and symbol in self.refs.prices

    def value_cr(self, symbol: str) -> float | None:
        return self.refs.values.get(symbol) if self.refs is not None else None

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
    gap_pct: float               # the stock's gap from its 15:29 price the session before, %, at the last check
    nifty_pct: float | None      # NIFTY's, %
    prev_close: float            # the gap's base: that 15:29 price (or the official close, when not recorded)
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
    market_pct: float | None = None  # the market's gap (the median liquid stock's), %, which a gap fade must follow
    base_1529: bool = True       # prev_close is the 15:29 price the research used (else the official close)
    fingerprint: str = ""        # the settings the paper trade was made under (``fingerprint``), set at its entry

    @property
    def key(self) -> tuple[str, str]:
        return self.rule, self.symbol


def pct(price: float, base: float) -> float:
    return (price / base - 1) * 100


def gap_side(gap: float, market: float | None, large: bool) -> int | None:
    """The gap fade's side (1, buy), or None: a gap down of 2-8% (3-8% large) while the market's gap is down too.
    A gap up is never sold: in the research's test that side made about nothing."""
    low = LARGE_GAP_MIN_PCT if large else GAP_MIN_PCT
    if market is None or market >= 0 or not low <= -gap <= GAP_MAX_PCT:
        return None
    return 1


def weak_open(nifty: float | None) -> bool:
    """A day the results short sits out: NIFTY's gap from its 15:29 price is below -0.09%."""
    return nifty is not None and nifty < WEAK_OPEN_PCT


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


def market_gap(quotes: Quotes, price: Callable[[str], float | None], symbols: Iterable[str],
               least: int = MIN_MARKET_STOCKS) -> tuple[float | None, int]:
    """The market's gap: the median gap of ``symbols`` (the liquid stocks) at ``price``, and how many were priced;
    None while fewer than ``least`` are."""
    gaps = [g for s in symbols if (g := gap_of(quotes, s, price(s))) is not None]
    if not gaps or len(gaps) < least:
        return None, len(gaps)
    return round(statistics.median(gaps), 2), len(gaps)


def joined(*notes: str) -> str:
    return "; ".join(n for n in notes if n)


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


@dataclass(frozen=True, slots=True)
class Match:
    """A rule holding for a stock: the side, the filings behind it, whether every check could be made (and why not),
    a note to show, and, at the open, why the rule sits the day out (the results short on a weak open)."""

    side: int
    filings: tuple[Filing, ...]
    checked: bool
    check_note: str
    note: str = ""
    skip: str = ""


class StrategyBook:
    """Today's signals, moved along by ``step`` about once a second. ``step`` returns what happened, as (kind,
    signal): "new" a candidate seen while its tested entry can still be had (the one worth a buzz), "late" one first
    seen after that, "entered" and "dropped" a pre-open candidate at the auction's price, "closed" at its exit,
    "missed" when the app had no price to enter or exit with.

    ``universe`` is the stocks the rules may read (the F&O list; None reads every stock priced) and ``fno`` whether
    the F&O list is priced for them, which the trades' fingerprint records."""

    def __init__(self, cost_bps: Callable[[float], float], weights: dict[str, float] | None = None,
                 min_market: int = MIN_MARKET_STOCKS, universe: Iterable[str] | None = None,
                 fno: bool = True) -> None:
        self.cost_bps = cost_bps
        self.weights = WEIGHTS if weights is None else weights
        self.large = frozenset(self.weights)
        self.min_market = min_market
        self.universe = None if universe is None else frozenset(universe)
        self.fno = fno
        self.day: int | None = None
        self.signals: dict[tuple[str, str], Signal] = {}
        self.locked = False         # the auction rules were decided on the day's opening prices
        self.preopen_seen = False   # the feed sent pre-open (indicative) prices today
        self.nifty: tuple[float | None, str | None] = (None, None)  # NIFTY's gap and where it came from
        self.market: tuple[float | None, int] = (None, 0)  # the median liquid stock's gap, and how many were priced
        self.events: list[tuple[str, Signal]] = []

    def fingerprint(self, rule: str, cost_bps: float) -> str:
        return fingerprint(rule, cost_bps, self.fno, self.min_market)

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
        self._exits(now, quotes)
        return self.events

    def _roll(self, day: int, quotes: Quotes) -> None:
        if self.day is not None:  # a day the app left before its exits: take them now, or count them missed
            self._exits(day_start_utc(self.day) + 86_400, quotes)
        self.day, self.signals, self.locked = day, {}, False
        self.preopen_seen, self.nifty, self.market = False, (None, None), (None, 0)

    def window(self, rule: str, now: int | None = None) -> tuple[int, int]:
        """The night a rule reads filings over: 15:30 the session before to its cut-off (or ``now``, if earlier)."""
        assert self.day is not None
        end = day_start_utc(self.day) + FILINGS_TO[rule] * 60
        return prev_session_close(self.day), end if now is None else min(end, now)

    def _auction_out(self, quotes: Quotes, now: int, minute: int) -> bool:
        def price(s: str) -> float | None:
            return quotes.opening(s, now)

        return (minute >= LOCK_LATEST_MIN or price(INDEX) is not None
                or self._market(quotes, price)[0] is not None
                or index_gap(quotes, price, self.weights)[0] is not None)

    def liquid(self, quotes: Quotes) -> list[str]:
        """The stocks the rules read: in the universe (the F&O list), priced at least Rs 50 at 15:29, and at least
        Rs 50 crore traded the session before when the app saw it."""
        out = []
        for symbol in quotes.stocks():
            if self.universe is not None and symbol not in self.universe:
                continue
            base, value = quotes.prev_close(symbol), quotes.value_cr(symbol)
            if base is not None and base >= MIN_PRICE and (value is None or value >= MIN_VALUE_CR):
                out.append(symbol)
        return out

    def _market(self, quotes: Quotes, price: Callable[[str], float | None]) -> tuple[float | None, int]:
        return market_gap(quotes, price, self.liquid(quotes), self.min_market)

    @staticmethod
    def _base_note(quotes: Quotes, *symbols: str) -> str:
        """Why a gap is not read from the 15:29 price the research used ("" when it is)."""
        missing = [s for s in symbols if quotes.prev_close(s) is not None and not quotes.ref_1529(s)]
        if not missing:
            return ""
        return (f"no 15:29 price recorded the session before for {', '.join(missing)} (the app was not running "
                "then): the gap is from the official close, which the research did not use")

    def _rank(self, quotes: Quotes, sig: Signal) -> float:
        if sig.rule == "gap_fade":
            return abs(sig.gap_pct)
        return quotes.value_cr(sig.symbol) or 0.0

    # ----- the auction rules: results short and gap fade ----------------------------------------------------------
    def _pre_open(self, now: int, quotes: Quotes, filings: Filings | None) -> None:
        minute = ist_seconds_of_day(now) // 60

        def price(s: str) -> float | None:
            return quotes.indicative(s, now)

        self.nifty = index_gap(quotes, price, self.weights)
        self.market = self._market(quotes, price)
        early = minute < ORDERS_SHUT_MIN
        liquid = set(self.liquid(quotes))
        for symbol in quotes.stocks():
            seen = price(symbol)
            gap = gap_of(quotes, symbol, seen)
            if gap is None or seen is None:
                continue
            self.preopen_seen = True
            if symbol not in liquid:
                continue
            for rule in AUCTION_RULES:
                self._pre_open_rule(rule, symbol, seen, gap, now, early, quotes, filings)
        if minute >= ALERT_FROM_MIN:  # a buzz for each rule's 5 best ideas so far, once each
            for rule in AUCTION_RULES:
                if rule == "results_short" and weak_open(self.nifty[0]):
                    continue  # held back while NIFTY points to a weak open: the rule would sit the day out
                ideas = sorted((s for s in self.signals.values() if s.rule == rule and s.state == WATCH),
                               key=lambda s: -self._rank(quotes, s))
                for sig in ideas[:TOP_N]:
                    if not sig.alerted:
                        self._emit("new" if sig.early and early else "late", replace(sig, alerted=True))

    def _pre_open_rule(self, rule: str, symbol: str, price: float, gap: float, now: int, early: bool,
                       quotes: Quotes, filings: Filings | None) -> None:
        key = (rule, symbol)
        old = self.signals.get(key)
        found = self._auction_rule(rule, symbol, gap, now, quotes, filings)
        if found is None:
            if old is not None and old.state == WATCH:
                self.signals[key] = replace(old, state=DROPPED, gap_pct=gap, nifty_pct=self.nifty[0],
                                            market_pct=self.market[0], ref=price,
                                            note=f"indicative gap {gap:+.1f}%: outside the rule for now")
            return
        if old is None:
            self.signals[key] = Signal(rule, symbol, self.day or ist_day(now), found.side, gap, self.nifty[0],
                                       quotes.prev_close(symbol) or 0.0, price, found.filings, found.checked,
                                       found.check_note, now, early, market_pct=self.market[0],
                                       base_1529=quotes.ref_1529(symbol), note=found.note)
        else:
            self.signals[key] = replace(old, state=WATCH, side=found.side, gap_pct=gap, nifty_pct=self.nifty[0],
                                        market_pct=self.market[0], ref=price, filings=found.filings,
                                        checked=found.checked, check_note=found.check_note, note=found.note)

    def _auction_rule(self, rule: str, symbol: str, gap: float, now: int, quotes: Quotes, filings: Filings | None,
                      at_open: bool = False) -> Match | None:
        """The rule holding for ``symbol`` at ``gap`` (None when it does not). ``at_open``: decided on the auction's
        prices, when the weak-open filter is final."""
        start, end = self.window(rule, now)
        base = self._base_note(quotes, symbol)
        if rule == "gap_fade":
            side = gap_side(gap, self.market[0], symbol in self.large)
            if side is None:
                return None
            if filings is None:
                return Match(side, (), False, joined("news is off: the app could not check for overnight filings",
                                                     base))
            if any(f.filing and not NAV_FILING.search(f.subject) for f in filings.of(symbol, start, end)):
                return None
            if not filings.complete(start, end):
                return Match(side, (), False, joined(coverage_gap(filings.covered, start, end), base))
            return Match(side, (), not base, base)
        if abs(gap) >= RESULTS_GAP_MAX_PCT or filings is None:
            return None
        found = tuple(f for f in filings.of(symbol, start, end) if f.filing and RESULTS_FILING.search(f.subject))
        if not found:
            return None
        nifty, source = self.nifty
        if source == "index":
            base = self._base_note(quotes, symbol, INDEX)
        if nifty is None:
            unknown = ("NIFTY's opening gap is not known: the weak-open filter could not be checked" if at_open else
                       "NIFTY's gap is not known yet: the weak-open filter cannot be checked")
            return Match(-1, found, False, joined(unknown, base))
        if not weak_open(nifty):
            return Match(-1, found, not base, base)
        said = f"NIFTY {nifty:+.2f}% from its 15:29 price, below {WEAK_OPEN_PCT:+.2f}%"
        if at_open:
            return Match(-1, found, not base, base, skip=f"{said} at the open: a weak open, so the rule sits today out")
        return Match(-1, found, not base, base, note=f"{said} so far: if it opens like this, the rule sits today out "
                                                     "(no alert while it stays there)")

    def _lock(self, now: int, quotes: Quotes, filings: Filings | None) -> None:
        """Once the auction's prices are out, the rules are decided on them and the day's best 5 of each entered."""
        assert self.day is not None
        self.locked = True
        forecast = self.nifty[0] if self.preopen_seen else None  # NIFTY's last indicative gap, before 09:07

        def price(s: str) -> float | None:
            return quotes.opening(s, now)

        self.nifty = index_gap(quotes, price, self.weights)
        self.market = self._market(quotes, price)
        turned = self._turned(forecast)
        for key, sig in list(self.signals.items()):  # pre-open candidates that never reached a price
            if sig.state in (WATCH, DROPPED) and price(sig.symbol) is None:
                self._settle(key, sig, "no auction price seen")
        held: dict[str, list[Signal]] = {rule: [] for rule in AUCTION_RULES}
        for symbol in self.liquid(quotes):
            opened = price(symbol)
            gap = gap_of(quotes, symbol, opened)
            if gap is None or opened is None:
                continue
            for rule in AUCTION_RULES:
                key = (rule, symbol)
                old = self.signals.get(key)
                found = self._auction_rule(rule, symbol, gap, now, quotes, filings, at_open=True)
                if found is None:
                    if old is not None:
                        self._settle(key, old, f"auction gap {gap:+.1f}%: outside the rule, not traded")
                    continue
                base = old if old is not None else Signal(rule, symbol, self.day, found.side, gap, self.nifty[0],
                                                          quotes.prev_close(symbol) or 0.0, opened, found.filings,
                                                          found.checked, found.check_note, now, False,
                                                          base_1529=quotes.ref_1529(symbol))
                sig = replace(base, side=found.side, gap_pct=gap, nifty_pct=self.nifty[0], market_pct=self.market[0],
                              ref=opened, filings=found.filings, checked=found.checked, check_note=found.check_note)
                if found.skip:
                    self._settle(key, sig, joined(found.skip, turned if rule == "results_short" else ""))
                    continue
                held[rule].append(replace(sig, note=turned if rule == "results_short" else ""))
        entry_ts = day_start_utc(self.day) + AUCTION_MIN * 60
        for rule, sigs in held.items():
            sigs.sort(key=lambda s: -self._rank(quotes, s))
            for n, sig in enumerate(sigs):
                if n >= TOP_N:
                    self._settle(sig.key, sig, f"not among the day's {TOP_N} {RANK_WORD[rule]}: not traded")
                    continue
                cost = self.cost_bps(sig.ref)
                self._emit("entered" if sig.alerted or sig.early else "late",
                           replace(sig, state=OPEN, entry=sig.ref, entry_ts=entry_ts, cost_bps=cost,
                                   fingerprint=self.fingerprint(rule, cost), alerted=True))

    def _turned(self, forecast: float | None) -> str:
        """When NIFTY's open and its last indicative gap before 09:07 fall on different sides of the weak-open line,
        a note for the day's results shorts ("" otherwise)."""
        opened = self.nifty[0]
        if forecast is None or opened is None or weak_open(forecast) == weak_open(opened):
            return ""
        if weak_open(forecast):
            return (f"NIFTY stood at {forecast:+.2f}% before 09:07, a weak open, so no alert was sent; it opened "
                    f"{opened:+.2f}%")
        return f"NIFTY stood at {forecast:+.2f}% before 09:07, so the idea was alerted"

    def _settle(self, key: tuple[str, str], sig: Signal, why: str) -> None:
        """A pre-open candidate the auction did not confirm: shown, never counted."""
        dropped = replace(sig, state=DROPPED, note=why)
        if sig.alerted:
            self._emit("dropped", dropped)
        else:
            self.signals[key] = dropped

    # ----- exits --------------------------------------------------------------------------------------------------
    def _exits(self, now: int, quotes: Quotes) -> None:
        for sig in list(self.signals.values()):
            if sig.state != OPEN:
                continue
            rule = RULES[sig.rule]
            exit_ts = day_start_utc(sig.day) + rule.exit_min * 60
            if now < exit_ts:
                continue
            price = quotes.at(sig.symbol, exit_ts - 1)  # the close of the minute before ``exit_min``
            if price is None:
                self._emit("missed", replace(sig, state=MISSED,
                                             note=f"no price for {rule.exit}: the app was not running then"))
                continue
            self._emit("closed", replace(sig, state=CLOSED, exit=round(price, 2), exit_ts=exit_ts))

    def _emit(self, kind: str, sig: Signal) -> None:
        self.signals[sig.key] = sig
        self.events.append((kind, sig))

    def rows(self) -> list[Signal]:
        order = {r: i for i, r in enumerate(RULES)}
        return sorted(self.signals.values(), key=lambda s: (order[s.rule], s.state == DROPPED, -abs(s.gap_pct)))


# ----- records and the forward tally ---------------------------------------------------------------------------
def record(sig: Signal) -> dict[str, Any]:
    """A finished paper trade, as stored (one JSON line each), with the settings it was made under."""
    res = result_bps(sig, sig.exit)
    return {"rule": sig.rule, "symbol": sig.symbol, "day": sig.day, "side": sig.side, "gap_pct": sig.gap_pct,
            "nifty_pct": sig.nifty_pct, "entry": sig.entry, "entry_ts": sig.entry_ts, "exit": sig.exit,
            "exit_ts": sig.exit_ts, "cost_bps": round(sig.cost_bps, 1), "gross_bps": res[0] if res else None,
            "net_bps": res[1] if res else None, "checked": sig.checked, "early": sig.early, "seen": sig.seen,
            "filings": [f.subject for f in sig.filings][:3], "prev_close": sig.prev_close,
            "base_1529": sig.base_1529, "market_pct": sig.market_pct, "check_note": sig.check_note,
            "bucket": "registered", "settings_fingerprint": sig.fingerprint}


def standing(row: dict[str, Any]) -> str:
    """Where a finished paper trade stands in the registered forward test: "counted", "unchecked" (registered
    settings, but a check could not be made), "changed" (made under other settings) or "before" (made before the
    first registered session, or by an app that kept no fingerprint)."""
    if int(row.get("day") or 0) < REGISTERED_FROM or not row.get("settings_fingerprint"):
        return "before"
    if row["settings_fingerprint"] != REGISTERED.get(str(row.get("rule"))):
        return "changed"
    return "counted" if row.get("checked") else "unchecked"


def tally(records: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per rule, the registered forward test: the trades made under the registered settings, from the first
    registered session, whose checks could all be made (count, wins, mean after costs in bps with its standard error,
    and the same for those seen early enough to enter as tested). Trades made under changed settings, and those from
    before the registration, are summed apart and never counted."""
    out: dict[str, dict[str, Any]] = {}
    for key in RULES:
        rows = [r for r in records if r.get("rule") == key and r.get("net_bps") is not None]
        by = {kind: [r for r in rows if standing(r) == kind] for kind in ("counted", "unchecked", "changed", "before")}
        counted = [float(r["net_bps"]) for r in by["counted"]]
        early = [float(r["net_bps"]) for r in by["counted"] if r.get("early")]
        out[key] = {"n": len(counted), "wins": sum(1 for x in counted if x > 0), **mean_se(counted),
                    "early": {"n": len(early), **mean_se(early)}, "uncounted": len(by["unchecked"]),
                    "total_bps": round(sum(counted), 1), "fingerprint": REGISTERED[key],
                    **{kind: {"n": len(by[kind]), **mean_se([float(r["net_bps"]) for r in by[kind]])}
                       for kind in ("changed", "before")}}
    return out


def mean_se(xs: Sequence[float]) -> dict[str, float | None]:
    if not xs:
        return {"mean_bps": None, "se_bps": None}
    mean = sum(xs) / len(xs)
    if len(xs) < 2:
        return {"mean_bps": round(mean, 1), "se_bps": None}
    var = sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)
    return {"mean_bps": round(mean, 1), "se_bps": round(math.sqrt(var / len(xs)), 1)}
