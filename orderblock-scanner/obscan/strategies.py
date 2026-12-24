"""Three intraday strategies, run as paper trades: each day's candidates with the reason, the entry, the planned exit,
the running result after costs, and a forward tally per strategy. Display and alerts only: nothing here places an
order, and nothing here changes an alert, grade or plan of the zone setups, or their registered forward test.

The rules are the research chat's exact backtest rules (another Claude session, 24 Dec 2026, on NSE minute data
2022-26 after its own costs). This app has not re-run those backtests: it checks the rules live, as written below,
and counts the results.

Every gap is read from the last traded price at 15:29 the session before (the stock's and NIFTY's), not from the
official close (the 15:00-15:30 average), as the research did. The app records those prices when it runs through
15:29; the day after one it missed, the official close stands in, and that day's ideas are shown but not counted.

``gap_fade``      a liquid stock whose auction price is 2% to 8% from its 15:29 price (3% to 8% for a NIFTY 50
                  member), the same way as the market's gap (the median gap of the liquid stocks), with no NSE filing
                  from the company (a fund's NAV aside) between 15:30 the session before and 09:07. Fade it at the
                  auction price (buy a gap down, sell a gap up); exit at the 15:00-15:30 VWAP. The day's 5 largest gaps.
``results_short`` a liquid stock that filed "Financial Result Updates" or "Integrated Filing- Financial" with NSE
                  between 15:30 the session before and 09:07, whose auction price is less than 2% from its 15:29 price.
                  Sell it at the auction price; buy back at the 15:00-15:30 VWAP. The day's 5 most traded.
``order_fade``    a stock whose move to the 09:16 close differs from NIFTY's by more than 1 point (of %), either way,
                  after an NSE filing under "Bagging/Receiving of orders/contracts" between 15:30 the session before
                  and 09:15. Fade the move at the 09:16 close; exit at the 09:46 close. A win only reported in
                  headlines is shown apart and not counted.

Liquid here: priced at least Rs 50 at 15:29, with at least Rs 50 crore traded the session before when the app saw it,
and no split or bonus entered for the day in Settings. The research asked for a 20-day median of Rs 50 crore and 60
days listed; the app prices the F&O stocks (all long listed and far above that) and the extra ones named in Settings.

The auction price can only be had by an order placed while the exchange takes pre-open orders (09:00 to 09:07): a
signal counts as reachable ("early") only when the app saw it on the indicative price before 09:07. Signals are
still kept when seen later, at the auction price, as the rule was tested; the tally shows both.
"""

from __future__ import annotations

import math
import re
import statistics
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
TOP_N = 5                          # the research traded the day's 5 largest gaps, and the 5 most traded results stocks
MIN_PRICE = 50.0                   # rupees at 15:29: the research's liquid stocks
MIN_VALUE_CR = 50.0                # rupees crore traded (the research: a 20-day median; here the session before)
MIN_MARKET_STOCKS = 20             # the market's gap is a median of at least this many liquid stocks
ALERT_FROM_MIN = PRE_OPEN_MIN + 2   # 09:02: the first two minutes' indicative prices swing on few orders
LOCK_MIN = AUCTION_MIN + 1          # 09:09: the auction's prices are out
LOCK_LATEST_MIN = NSE_OPEN_MIN + 5  # without the market's open by 09:20, decide with what there is
ORDER_BAR_MIN = NSE_OPEN_MIN + 1    # 09:16: the order fade is read and entered at this minute's close
ORDER_ENTRY_MIN = ORDER_BAR_MIN + 1  # 09:17: when the 09:16 close is known
ORDER_EXIT_MIN = ORDER_BAR_MIN + 31  # 09:47: when the 09:46 close is known
VWAP_FROM_MIN = 15 * 60             # the auction rules exit at the 15:00-15:30 VWAP
MIN_INDEX_COVER = 0.6               # NIFTY's gap from its members needs this much of its weight priced
FILINGS_TO = {"gap_fade": ORDERS_SHUT_MIN, "results_short": ORDERS_SHUT_MIN, "order_fade": NSE_OPEN_MIN}
NAV_FILING = re.compile(r"\bNAV\b|net asset value", re.IGNORECASE)
RESULTS_FILING = re.compile(r"financial results? updates?|integrated filing\W*financial", re.IGNORECASE)
ORDER_FILING = re.compile(r"bagging\W*receiving of orders?", re.IGNORECASE)
RANK_WORD = {"gap_fade": "largest gaps", "results_short": "most traded (rupees the session before)"}
EXIT_NOTE = {"minutes": "the feed sent no traded volume: exited at the average of the minutes' prices, 15:00-15:30"}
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
    exit: str           # where it is exited
    exit_min: int       # minute of the day (Indian time) the exit is known, and taken
    vwap: bool          # exited at the 15:00-15:30 volume-weighted average price
    claim: str          # what the research chat measured, in its words


RULES: dict[str, Rule] = {r.key: r for r in (
    Rule("gap_fade", "Auction gap fade",
         "A liquid stock opens 2-8% away from its last price at 15:29 the session before (3-8% for a NIFTY 50 "
         "stock), the same way as the market (the median stock's gap), with no NSE filing from the company "
         "overnight. Bet on part of the gap closing: buy a gap down, sell a gap up. The day's 5 largest gaps only.",
         "the pre-open auction price (an order placed 09:00-09:07)", "the 15:00-15:30 VWAP", NSE_CLOSE_MIN, True,
         "+52.6 bps a trade after costs over 1,991 trades in 2022-24 and +51.4 over 1,241 in 2025-26; entering at "
         "09:15 instead of the auction lost most of it"),
    Rule("results_short", "Results-day short",
         "A liquid stock filed its results with NSE overnight (Financial Result Updates or Integrated Filing- "
         "Financial) and opens less than 2% from its last price at 15:29 the session before. Sell it at the open and "
         "buy it back over the last half hour. The day's 5 most traded only.",
         "the pre-open auction price (an order placed 09:00-09:07)", "the 15:00-15:30 VWAP", NSE_CLOSE_MIN, True,
         "+44.4 bps a trade after costs over 316 trades in 2024 and +56.3 over 732 in 2025-26; needs an intraday "
         "short or the stock future"),
    Rule("order_fade", "Order-win fade",
         "A stock filed an order or contract win with NSE overnight (Bagging/Receiving of orders/contracts) and by "
         "the 09:16 close has moved more than 1 point (of %) more than NIFTY, either way. Fade the move at the 09:16 "
         "close and close it at the 09:46 close.",
         "the 09:16 close", "the 09:46 close", ORDER_EXIT_MIN, False,
         "+31 to +46 bps a trade after costs over 51 trades since Feb 2024, with no separate test period; entering "
         "at 09:20 and leaving at 10:20 also held"),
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
    def prev_close(self, symbol: str) -> float | None: ...  # the gap's base: the 15:29 price, else the official close
    def ref_1529(self, symbol: str) -> bool: ...  # whether ``prev_close`` is the last traded price at 15:29
    def value_cr(self, symbol: str) -> float | None: ...  # rupees crore traded the session before, when seen
    def indicative(self, symbol: str, now: int) -> float | None: ...
    def opening(self, symbol: str, now: int) -> float | None: ...
    def at(self, symbol: str, ts: int) -> float | None: ...
    def vwap(self, symbol: str, start: int, end: int) -> tuple[float, str] | None: ...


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

    def vwap(self, symbol: str, start: int, end: int) -> tuple[float, str] | None:
        return self.book.vwap(symbol, start, end)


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


def gap_side(gap: float, market: float | None, large: bool) -> int | None:
    """The gap fade's side, or None: 2-8% (3-8% large), the same way as a market gap that is not flat."""
    low = LARGE_GAP_MIN_PCT if large else GAP_MIN_PCT
    if market is None or market == 0 or not low <= abs(gap) <= GAP_MAX_PCT or (gap > 0) != (market > 0):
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


class StrategyBook:
    """Today's signals, moved along by ``step`` about once a second. ``step`` returns what happened, as (kind,
    signal): "new" a candidate seen while its tested entry can still be had (the one worth a buzz), "late" one first
    seen after that, "entered" and "dropped" a pre-open candidate at the auction's price, "closed" at its exit,
    "missed" when the app had no price to enter or exit with."""

    def __init__(self, cost_bps: Callable[[float], float], weights: dict[str, float] | None = None,
                 min_market: int = MIN_MARKET_STOCKS) -> None:
        self.cost_bps = cost_bps
        self.weights = WEIGHTS if weights is None else weights
        self.large = frozenset(self.weights)
        self.min_market = min_market
        self.day: int | None = None
        self.signals: dict[tuple[str, str], Signal] = {}
        self.locked = False         # the auction rules were decided on the day's opening prices
        self.orders_done = False    # the order fade was read at the 09:16 close
        self.preopen_seen = False   # the feed sent pre-open (indicative) prices today
        self.nifty: tuple[float | None, str | None] = (None, None)  # NIFTY's gap and where it came from
        self.market: tuple[float | None, int] = (None, 0)  # the median liquid stock's gap, and how many were priced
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
        if not self.orders_done and ORDER_ENTRY_MIN <= minute < NSE_CLOSE_MIN:
            self._orders(now, quotes, filings)
        self._exits(now, quotes)
        return self.events

    def _roll(self, day: int, quotes: Quotes) -> None:
        if self.day is not None:  # a day the app left before its exits: take them now, or count them missed
            self._exits(day_start_utc(self.day) + 86_400, quotes)
        self.day, self.signals, self.locked, self.orders_done = day, {}, False, False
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
        """The stocks the auction rules read: priced at least Rs 50 at 15:29, and at least Rs 50 crore traded the
        session before when the app saw it."""
        out = []
        for symbol in quotes.stocks():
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

    # ----- the auction rules: gap fade and results short ----------------------------------------------------------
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
        side, filed, checked, note = found
        if old is None:
            self.signals[key] = Signal(rule, symbol, self.day or ist_day(now), side, gap, self.nifty[0],
                                       quotes.prev_close(symbol) or 0.0, price, filed, checked, note, now, early,
                                       market_pct=self.market[0], base_1529=quotes.ref_1529(symbol))
        else:
            self.signals[key] = replace(old, state=WATCH, side=side, gap_pct=gap, nifty_pct=self.nifty[0],
                                        market_pct=self.market[0], ref=price, filings=filed, checked=checked,
                                        check_note=note, note="")

    def _auction_rule(self, rule: str, symbol: str, gap: float, now: int, quotes: Quotes,
                      filings: Filings | None) -> tuple[int, tuple[Filing, ...], bool, str] | None:
        """(side, the filings behind it, whether every check could be made, why not) when the rule holds."""
        start, end = self.window(rule, now)
        base = self._base_note(quotes, symbol)
        if rule == "gap_fade":
            side = gap_side(gap, self.market[0], symbol in self.large)
            if side is None:
                return None
            if filings is None:
                return side, (), False, joined("news is off: the app could not check for overnight filings", base)
            if any(f.filing and not NAV_FILING.search(f.subject) for f in filings.of(symbol, start, end)):
                return None
            if not filings.complete(start, end):
                return side, (), False, joined(coverage_gap(filings.covered, start, end), base)
            return side, (), not base, base
        if abs(gap) >= RESULTS_GAP_MAX_PCT or filings is None:
            return None
        found = tuple(f for f in filings.of(symbol, start, end) if f.filing and RESULTS_FILING.search(f.subject))
        return (-1, found, not base, base) if found else None

    def _lock(self, now: int, quotes: Quotes, filings: Filings | None) -> None:
        """Once the auction's prices are out, the rules are decided on them and the day's best 5 of each entered."""
        assert self.day is not None
        self.locked = True

        def price(s: str) -> float | None:
            return quotes.opening(s, now)

        self.nifty = index_gap(quotes, price, self.weights)
        self.market = self._market(quotes, price)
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
                found = self._auction_rule(rule, symbol, gap, now, quotes, filings)
                if found is None:
                    if old is not None:
                        self._settle(key, old, f"auction gap {gap:+.1f}%: outside the rule, not traded")
                    continue
                side, filed, checked, note = found
                base = old if old is not None else Signal(rule, symbol, self.day, side, gap, self.nifty[0],
                                                          quotes.prev_close(symbol) or 0.0, opened, filed, checked,
                                                          note, now, False, base_1529=quotes.ref_1529(symbol))
                held[rule].append(replace(base, side=side, gap_pct=gap, nifty_pct=self.nifty[0],
                                          market_pct=self.market[0], ref=opened, filings=filed, checked=checked,
                                          check_note=note))
        entry_ts = day_start_utc(self.day) + AUCTION_MIN * 60
        for rule, sigs in held.items():
            sigs.sort(key=lambda s: -self._rank(quotes, s))
            for n, sig in enumerate(sigs):
                if n >= TOP_N:
                    self._settle(sig.key, sig, f"not among the day's {TOP_N} {RANK_WORD[rule]}: not traded")
                    continue
                self._emit("entered" if sig.alerted else "late",
                           replace(sig, state=OPEN, entry=sig.ref, entry_ts=entry_ts, cost_bps=self.cost_bps(sig.ref),
                                   note="", alerted=True))

    def _settle(self, key: tuple[str, str], sig: Signal, why: str) -> None:
        """A pre-open candidate the auction did not confirm: shown, never counted."""
        dropped = replace(sig, state=DROPPED, note=why)
        if sig.alerted:
            self._emit("dropped", dropped)
        else:
            self.signals[key] = dropped

    # ----- the order fade ---------------------------------------------------------------------------------------
    def _orders(self, now: int, quotes: Quotes, filings: Filings | None) -> None:
        """At the 09:16 close: stocks that moved more than 1 point (of %) away from NIFTY, either way, after an order
        win filed overnight (or only reported, shown apart). Entered at that close."""
        assert self.day is not None
        self.orders_done = True
        entry_ts = day_start_utc(self.day) + ORDER_ENTRY_MIN * 60

        def price(s: str) -> float | None:
            return quotes.at(s, entry_ts - 1)

        nifty = index_gap(quotes, price, self.weights)[0]
        if filings is None or nifty is None:
            return
        start, end = self.window("order_fade", now)
        early = ist_seconds_of_day(now) // 60 == ORDER_ENTRY_MIN
        for symbol in quotes.stocks():
            night = filings.of(symbol, start, end)
            filed = tuple(f for f in night if f.filing and ORDER_FILING.search(f.subject))
            heard = tuple(f for f in night if not f.filing and f.kind == "order")
            at_close = price(symbol)
            move = gap_of(quotes, symbol, at_close)
            if not (filed or heard) or move is None or at_close is None or abs(move - nifty) <= ORDER_AHEAD_PCT:
                continue
            base = self._base_note(quotes, symbol, INDEX)
            note = base if filed else joined("only reported in headlines, with no NSE order filing overnight: shown "
                                             "apart, not counted", base)
            self._emit("new" if early else "late", Signal(
                "order_fade", symbol, self.day, -1 if move > nifty else 1, move, nifty,
                quotes.prev_close(symbol) or 0.0, at_close, filed or heard, not note, note, now, early, state=OPEN,
                alerted=True, entry=at_close, entry_ts=entry_ts, cost_bps=self.cost_bps(at_close),
                base_1529=quotes.ref_1529(symbol)))

    # ----- exits --------------------------------------------------------------------------------------------------
    def _exits(self, now: int, quotes: Quotes) -> None:
        for sig in list(self.signals.values()):
            if sig.state != OPEN:
                continue
            rule = RULES[sig.rule]
            exit_ts = day_start_utc(sig.day) + rule.exit_min * 60
            if now < exit_ts:
                continue
            how = ""
            if rule.vwap:
                found = quotes.vwap(sig.symbol, day_start_utc(sig.day) + VWAP_FROM_MIN * 60, exit_ts)
                price, how = found if found is not None else (None, "")
            else:
                price = quotes.at(sig.symbol, exit_ts - 1)
            if price is None:
                self._emit("missed", replace(sig, state=MISSED,
                                             note=f"no price for {rule.exit}: the app was not running then"))
                continue
            self._emit("closed", replace(sig, state=CLOSED, exit=round(price, 2), exit_ts=exit_ts,
                                         note=EXIT_NOTE.get(how, "")))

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
            "filings": [f.subject for f in sig.filings][:3], "prev_close": sig.prev_close,
            "base_1529": sig.base_1529, "market_pct": sig.market_pct, "check_note": sig.check_note}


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
