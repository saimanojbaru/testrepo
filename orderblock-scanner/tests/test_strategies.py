"""The two paper strategies: the rules, the day's timeline from the pre-open to the exits, the settings fingerprint
and the registered tally."""

from __future__ import annotations

import struct
from collections.abc import Callable
from datetime import date

import pytest

from obscan.drivers import PriceBook
from obscan.feeds import kite, upstox
from obscan.feeds import protowire as pw
from obscan.models import Tick
from obscan.strategies import (
    CLOSED,
    DROPPED,
    MISSED,
    OPEN,
    REGISTERED,
    REGISTERED_FROM,
    RESEARCH_COST_BPS,
    WATCH,
    BookQuotes,
    CloseRefs,
    Filing,
    Filings,
    StrategyBook,
    fingerprint,
    gap_side,
    hhmm,
    index_gap,
    is_session,
    mean_se,
    prev_session_close,
    record,
    result_bps,
    standing,
    tally,
    weak_open,
)
from obscan.timeutil import day_start_utc

DAY = (date(2026, 12, 29) - date(1970, 1, 1)).days  # a Tuesday
NIGHT = prev_session_close(DAY)                       # Monday 15:30


def at(hh: int, mm: int, ss: int = 0, day: int = DAY) -> int:
    return day_start_utc(day) + hh * 3600 + mm * 60 + ss


class FakeQuotes:
    """``prev`` is each gap's base: the 15:29 price, except for the symbols in ``official`` (the official close)."""

    def __init__(self, prev: dict[str, float], indicative: dict[str, float] | None = None,
                 opening: dict[str, float] | None = None,
                 path: dict[str, Callable[[int], float | None]] | None = None,
                 vwaps: dict[str, float] | None = None, values: dict[str, float] | None = None,
                 official: set[str] | None = None) -> None:
        self.prev, self.ind, self.open, self.path = prev, indicative or {}, opening or {}, path or {}
        self.vwaps, self.values, self.official = vwaps or {}, values or {}, official or set()

    def stocks(self) -> list[str]:
        return [s for s in self.prev if s != "NIFTY"]

    def prev_close(self, symbol: str) -> float | None:
        return self.prev.get(symbol)

    def ref_1529(self, symbol: str) -> bool:
        return symbol not in self.official

    def value_cr(self, symbol: str) -> float | None:
        return self.values.get(symbol)

    def vwap(self, symbol: str, start: int, end: int) -> tuple[float, str] | None:
        if symbol in self.vwaps:
            return self.vwaps[symbol], "vwap"
        prices = [self.at(symbol, ts) for ts in range(start, end, 60)]
        if not prices or any(p is None for p in prices):
            return None
        return sum(prices) / len(prices), "minutes"

    def indicative(self, symbol: str, now: int) -> float | None:
        return self.ind.get(symbol)

    def opening(self, symbol: str, now: int) -> float | None:
        return self.open.get(symbol)

    def at(self, symbol: str, ts: int) -> float | None:
        fn = self.path.get(symbol)
        return fn(ts) if fn else None


def full_record(start: int = NIGHT - 60, end: int | None = None, items: list[Filing] | None = None) -> Filings:
    return Filings(items or [], covered=(start, at(9, 15) if end is None else end))


def book(weights: dict[str, float] | None = None, min_market: int = 1,
         universe: set[str] | None = None) -> StrategyBook:
    return StrategyBook(lambda price: 10.0, weights={"ZZZ": 1.0} if weights is None else weights,
                        min_market=min_market, universe=universe)


def kinds(events) -> list[tuple[str, str, str]]:
    return [(k, s.rule, s.symbol) for k, s in events]


# ----- calendar and small rules ----------------------------------------------------------------------------------
def test_sessions_skip_weekends_and_fixed_date_holidays() -> None:
    monday = (date(2026, 12, 28) - date(1970, 1, 1)).days
    assert not is_session(monday - 3)  # Christmas, a Friday
    assert not is_session(monday - 1) and not is_session(monday - 2)
    assert is_session(monday) and is_session(DAY)
    assert prev_session_close(monday) == at(15, 30, day=monday - 4)  # Thursday 24 Dec
    assert prev_session_close(DAY) == at(15, 30, day=monday)
    assert hhmm(at(9, 7)) == "09:07" and hhmm(None) == "--:--"


def test_gap_side_buys_a_gap_down_in_the_band_with_the_market_down_and_never_sells() -> None:
    assert gap_side(-3.5, -0.8, False) == 1        # a gap down with the market down: buy it
    assert gap_side(2.4, 0.6, False) is None        # a gap up with the market up: no longer sold (28 Dec 2026)
    assert gap_side(-3.5, 0.4, False) is None       # against the market
    assert gap_side(-3.5, 0.0, False) is None       # the market flat
    assert gap_side(-3.5, None, False) is None      # the market not known
    assert gap_side(-1.9, -0.8, False) is None and gap_side(-8.5, -0.8, False) is None
    assert gap_side(-2.0, -0.8, False) == 1 and gap_side(-8.0, -0.8, False) == 1  # both ends of the band count
    assert gap_side(-2.5, -0.8, True) is None and gap_side(-3.0, -0.8, True) == 1  # NIFTY 50 stocks: 3-8%


def test_the_weak_open_line_is_strictly_below_minus_0_09() -> None:
    assert weak_open(-0.1) and weak_open(-2.0)
    assert not weak_open(-0.09) and not weak_open(0.0) and not weak_open(None)


def test_index_gap_uses_the_index_else_enough_of_its_members() -> None:
    q = FakeQuotes({"NIFTY": 20000.0, "A": 100.0, "B": 100.0, "C": 100.0})
    weights = {"A": 0.5, "B": 0.3, "C": 0.2}
    assert index_gap(q, {"NIFTY": 19800.0}.get, weights) == (-1.0, "index")
    assert index_gap(q, {"A": 98.0, "B": 96.0}.get, weights) == (-2.75, "members")  # 80% of the weight
    assert index_gap(q, {"A": 98.0}.get, weights) == (None, None)                   # 50%: too little
    assert index_gap(q, {}.get, {}) == (None, None)
    assert index_gap(q, {"NIFTY": 30000.0}.get, weights) == (None, None)  # a 50% "gap" is a bad print


# ----- gap fade ---------------------------------------------------------------------------------------------------
def test_gap_fade_seen_in_the_pre_open_is_alerted_entered_at_the_auction_and_closed() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, indicative={"AAA": 96.5, "NIFTY": 19840.0})
    b, record_ = book(), full_record()
    assert b.step(at(9, 1), q, record_) == []  # seen, held back until 09:02
    sig = b.signals[("gap_fade", "AAA")]
    assert (sig.side, sig.gap_pct, sig.nifty_pct, sig.early, sig.checked, sig.alerted) == (1, -3.5, -0.8, True, True,
                                                                                            False)
    assert b.preopen_seen and b.nifty == (-0.8, "index") and b.market == (-3.5, 1) and sig.market_pct == -3.5
    assert kinds(b.step(at(9, 2), q, record_)) == [("new", "gap_fade", "AAA")]
    assert b.step(at(9, 3), q, record_) == []  # once
    q.ind, q.open = {}, {"AAA": 96.0, "NIFTY": 19800.0}
    assert b.step(at(9, 8, 30), q, record_) == []  # the auction is still settling
    (kind, entered), = b.step(at(9, 9), q, record_)
    assert kind == "entered" and (entered.state, entered.entry, entered.gap_pct, entered.cost_bps) == (OPEN, 96.0,
                                                                                                       -4.0, 10.0)
    assert entered.entry_ts == at(9, 8)
    q.vwaps = {"AAA": 97.0}  # the 15:00-15:30 VWAP
    assert b.step(at(15, 29, 59), q, record_) == []
    (kind, closed), = b.step(at(15, 30), q, record_)
    assert kind == "closed" and (closed.state, closed.exit, closed.exit_ts, closed.note) == (CLOSED, 97.0,
                                                                                            at(15, 30), "")
    assert result_bps(closed, closed.exit) == (104.2, 94.2)
    stored = record(closed)
    assert (stored["net_bps"], stored["gross_bps"], stored["checked"], stored["early"]) == (94.2, 104.2, True, True)
    assert b.step(at(15, 16), q, record_) == []


def test_an_overnight_exchange_filing_rules_a_gap_out_but_a_news_report_does_not() -> None:
    q = FakeQuotes({"AAA": 100.0, "BBB": 50.0, "NIFTY": 20000.0},
                   indicative={"AAA": 96.5, "BBB": 48.0, "NIFTY": 19840.0})
    filed = Filing("AAA", NIGHT + 3600, "Outcome of Board Meeting", "other", "NSE filings", True)
    report = Filing("BBB", NIGHT + 3600, "BBB shares may fall", "other", "ET Markets", False)
    earlier = Filing("BBB", NIGHT - 600, "Press Release", "other", "NSE filings", True)  # before the window
    b = book()
    assert kinds(b.step(at(9, 2), q, full_record(items=[filed, report, earlier]))) == [("new", "gap_fade", "BBB")]
    nav = Filing("AAA", NIGHT + 3600, "Net Asset Value (NAV) for the day", "other", "NSE filings", True)
    after = Filing("AAA", at(9, 8), "Outcome of Board Meeting", "other", "NSE filings", True)  # after 09:07
    fund = book()
    assert kinds(fund.step(at(9, 2), q, full_record(items=[nav, report]))) == [("new", "gap_fade", "BBB"),
                                                                                ("new", "gap_fade", "AAA")]
    q.ind, q.open = {}, {"AAA": 96.5, "BBB": 48.0, "NIFTY": 19840.0}
    assert kinds(fund.step(at(9, 9), q, full_record(items=[nav, report, after]))) == [
        ("entered", "gap_fade", "BBB"), ("entered", "gap_fade", "AAA")]


def test_a_filing_up_to_0907_rules_a_gap_out_at_the_auction() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, indicative={"AAA": 96.5, "NIFTY": 19840.0})
    b = book()
    assert kinds(b.step(at(9, 2), q, full_record())) == [("new", "gap_fade", "AAA")]
    late_filing = Filing("AAA", at(9, 5), "Outcome of Board Meeting", "other", "NSE filings", True)
    q.ind, q.open = {}, {"AAA": 96.5, "NIFTY": 19840.0}
    (kind, sig), = b.step(at(9, 9), q, full_record(items=[late_filing]))
    assert (kind, sig.state, sig.note) == ("dropped", DROPPED, "auction gap -3.5%: outside the rule, not traded")


def test_gaps_are_shown_but_not_counted_when_the_night_could_not_be_checked() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, indicative={"AAA": 96.5, "NIFTY": 19840.0})
    late_start = book()
    late_start.step(at(9, 2), q, full_record(start=NIGHT + 7200))
    sig = late_start.signals[("gap_fade", "AAA")]
    assert not sig.checked and "does not cover the whole night" in sig.check_note and "Dec 17:30" in sig.check_note
    no_record = book()
    no_record.step(at(9, 2), q, Filings([], None))
    assert "no NSE filing record" in no_record.signals[("gap_fade", "AAA")].check_note
    stalled = book()  # the record began in time, but its reads stopped before the pre-open
    stalled.step(at(9, 2), q, full_record(end=at(8, 40)))
    assert "does not reach 09:02 (last read 29 Dec 08:40)" in stalled.signals[("gap_fade", "AAA")].check_note
    q.ind, q.open = {}, {"AAA": 96.5, "NIFTY": 19840.0}
    (_, sig), = stalled.step(at(9, 9), q, full_record(end=at(9, 6)))
    assert not sig.checked and "does not reach 09:07 (last read 29 Dec 09:06)" in sig.check_note
    news_off = book()
    news_off.step(at(9, 2), FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, indicative={"AAA": 96.5}), None)
    sig = news_off.signals[("gap_fade", "AAA")]
    assert not sig.checked and "news is off" in sig.check_note


def test_a_nifty_50_stock_needs_a_three_percent_gap() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, indicative={"AAA": 97.5, "NIFTY": 19840.0})
    large = book(weights={"AAA": 1.0})
    large.step(at(9, 2), q, full_record())
    assert ("gap_fade", "AAA") not in large.signals
    small = book()
    small.step(at(9, 2), q, full_record())
    assert ("gap_fade", "AAA") in small.signals


def test_a_pre_open_candidate_the_auction_does_not_confirm_is_dropped_not_traded() -> None:
    q = FakeQuotes({"AAA": 100.0, "BBB": 50.0, "NIFTY": 20000.0},
                   indicative={"AAA": 96.5, "BBB": 48.5, "NIFTY": 19840.0})
    b, record_ = book(), full_record()
    assert len(b.step(at(9, 2), q, record_)) == 2
    q.ind = {"AAA": 98.8, "BBB": 48.5, "NIFTY": 19840.0}  # AAA's indicative gap shrinks
    b.step(at(9, 5), q, record_)
    assert b.signals[("gap_fade", "AAA")].state == DROPPED
    assert "for now" in b.signals[("gap_fade", "AAA")].note
    q.ind, q.open = {}, {"AAA": 98.5, "NIFTY": 19800.0}  # and the auction leaves it at -1.5%; BBB never prints
    events = b.step(at(9, 9), q, record_)
    assert kinds(events) == [("dropped", "gap_fade", "BBB"), ("dropped", "gap_fade", "AAA")]
    notes = {s.symbol: s.note for _, s in events}
    assert notes == {"BBB": "no auction price seen", "AAA": "auction gap -1.5%: outside the rule, not traded"}


def test_a_candidate_first_seen_after_the_order_window_or_at_the_open_is_late() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, indicative={"AAA": 96.5, "NIFTY": 19840.0})
    b = book()
    (kind, sig), = b.step(at(9, 7, 10), q, full_record())
    assert kind == "late" and not sig.early
    kite_like = book()  # no indicative prices at all: the rule is checked on the auction's prices
    q.ind, q.open = {}, {"AAA": 96.0, "NIFTY": 19800.0}
    assert kite_like.step(at(9, 4), q, full_record()) == [] and not kite_like.preopen_seen
    (kind, sig), = kite_like.step(at(9, 9), q, full_record())
    assert kind == "late" and sig.state == OPEN and sig.entry == 96.0 and not sig.early and sig.checked


def test_without_the_markets_or_niftys_open_the_auction_rules_wait_until_0920() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, opening={"AAA": 99.5})
    results = Filing("AAA", NIGHT + 7200, "Financial Result Updates", "results", "NSE filings", True)
    b = book(min_market=2)
    assert b.step(at(9, 9), q, full_record(items=[results])) == [] and not b.locked
    (kind, sig), = b.step(at(9, 20), q, full_record(items=[results]))
    assert b.locked and b.nifty == (None, None) and (kind, sig.rule) == ("late", "results_short")
    assert not sig.checked and "the weak-open filter could not be checked" in sig.check_note  # entered, not counted


def test_nifty_from_its_members_unlocks_the_auction_rules_and_the_market_gap_decides_the_side() -> None:
    q = FakeQuotes({"AAA": 100.0, "M1": 10.0, "NIFTY": 20000.0}, opening={"AAA": 96.0, "M1": 10.1})
    b = book(weights={"M1": 1.0}, min_market=2)  # M1 (Rs 10) is not liquid: one stock cannot make a market gap
    assert b.step(at(9, 9), q, full_record()) == [] and b.locked
    assert b.nifty == (1.0, "members") and b.market == (None, 1)
    liquid = book(weights={"M1": 1.0})
    (kind, sig), = liquid.step(at(9, 9), q, full_record())
    assert liquid.market == (-4.0, 1) and (kind, sig.rule, sig.side, sig.nifty_pct) == ("late", "gap_fade", 1, 1.0)


def test_the_market_gap_is_the_median_liquid_stock_and_a_gap_up_is_not_sold() -> None:
    prev = {"UP1": 100.0, "DN1": 100.0, "DN2": 100.0, "CHEAP": 40.0, "THIN": 100.0, "NIFTY": 20000.0}
    ind = {"UP1": 103.0, "DN1": 97.0, "DN2": 99.0, "CHEAP": 36.0, "THIN": 90.0, "NIFTY": 20100.0}
    q = FakeQuotes(prev, indicative=ind, values={"UP1": 900.0, "THIN": 12.0})
    b = book()
    events = b.step(at(9, 2), q, full_record())
    # CHEAP (under Rs 50) and THIN (Rs 12 cr traded) are not liquid: the market is -1% (UP1, DN1, DN2), against NIFTY
    assert b.market == (-1.0, 3) and b.nifty == (0.5, "index")
    assert kinds(events) == [("new", "gap_fade", "DN1")] and events[0][1].side == 1  # UP1's +3% is not sold
    q.ind = {s: 2 * prev[s] - v for s, v in ind.items()}  # the mirror day: the market +1%, UP1 -3%, DN1 +3%
    mirror = book()
    assert mirror.step(at(9, 2), q, full_record()) == [] and mirror.market == (1.0, 3)


def test_the_rules_read_only_the_stocks_of_their_universe() -> None:
    q = FakeQuotes({"FNO": 100.0, "SME": 100.0, "NIFTY": 20000.0},
                   indicative={"FNO": 96.5, "SME": 95.0, "NIFTY": 19840.0})
    b = book(universe={"FNO"})
    assert kinds(b.step(at(9, 2), q, full_record())) == [("new", "gap_fade", "FNO")]
    assert b.liquid(q) == ["FNO"] and b.market == (-3.5, 1)  # nor does SME's gap count in the market's


# ----- results short ----------------------------------------------------------------------------------------------
def test_results_short_sells_a_quiet_open_after_overnight_results() -> None:
    q = FakeQuotes({"RES": 200.0, "BIG": 200.0, "CLR": 200.0, "NIFTY": 20000.0},
                   indicative={"RES": 201.0, "BIG": 205.0, "CLR": 201.0, "NIFTY": 20010.0})
    items = [Filing("RES", NIGHT + 3600, "Financial Result Updates", "results", "NSE filings", True),
             Filing("BIG", NIGHT + 3600, "Financial Result Updates", "results", "NSE filings", True),
             Filing("CLR", NIGHT + 3600, "Clarification - Financial Results", "other", "NSE filings", True)]
    b, record_ = book(), full_record(items=items)
    (kind, sig), = b.step(at(9, 2), q, record_)
    assert (kind, sig.rule, sig.symbol, sig.side, sig.checked) == ("new", "results_short", "RES", -1, True)
    assert sig.filings[0].subject == "Financial Result Updates"
    q.ind, q.open = {}, {"RES": 201.0, "BIG": 205.0, "CLR": 201.0, "NIFTY": 20010.0}
    assert kinds(b.step(at(9, 9), q, record_)) == [("entered", "results_short", "RES")]
    q.path = {"RES": lambda ts: 198.0}  # no traded volume: the minutes' average stands in, with a note
    (kind, sig), = b.step(at(15, 30), q, record_)
    assert kind == "closed" and result_bps(sig, sig.exit)[0] == pytest.approx(149.3, abs=0.1)
    assert "average of the minutes' prices" in sig.note


RESULTS = [Filing("RES", NIGHT + 3600, "Financial Result Updates", "results", "NSE filings", True)]


def test_a_weak_nifty_in_the_pre_open_holds_the_results_short_alert_until_it_recovers() -> None:
    q = FakeQuotes({"RES": 200.0, "NIFTY": 20000.0}, indicative={"RES": 201.0, "NIFTY": 19960.0})  # NIFTY -0.20%
    b, record_ = book(), full_record(items=RESULTS)
    assert b.step(at(9, 2), q, record_) == []  # if NIFTY opens like this, the rule sits the day out: no buzz
    sig = b.signals[("results_short", "RES")]
    assert sig.state == WATCH and not sig.alerted and sig.checked and "sits today out" in sig.note
    q.ind["NIFTY"] = 19982.0  # -0.09% is not below the line
    (kind, sig), = b.step(at(9, 4), q, record_)
    assert (kind, sig.symbol, sig.note, sig.nifty_pct) == ("new", "RES", "", -0.09)


def test_a_weak_open_drops_the_results_short_and_leaves_the_gap_fade() -> None:
    q = FakeQuotes({"RES": 200.0, "AAA": 100.0, "NIFTY": 20000.0},
                   indicative={"RES": 201.0, "AAA": 96.5, "NIFTY": 19990.0})
    b, record_ = book(), full_record(items=RESULTS)
    assert kinds(b.step(at(9, 2), q, record_)) == [("new", "results_short", "RES"), ("new", "gap_fade", "AAA")]
    q.ind, q.open = {}, {"RES": 201.0, "AAA": 96.5, "NIFTY": 19970.0}  # NIFTY opens -0.15%
    events = b.step(at(9, 9), q, record_)
    assert kinds(events) == [("dropped", "results_short", "RES"), ("entered", "gap_fade", "AAA")]
    dropped = events[0][1]
    assert dropped.state == DROPPED and dropped.note == (
        "NIFTY -0.15% from its 15:29 price, below -0.09% at the open: a weak open, so the rule sits today out; "
        "NIFTY stood at -0.05% before 09:07, so the idea was alerted")
    assert record(dropped)["net_bps"] is None  # a skipped day is no trade: nothing enters the tally


def test_a_nifty_that_recovers_by_the_open_enters_the_held_back_short_with_a_note() -> None:
    q = FakeQuotes({"RES": 200.0, "NIFTY": 20000.0}, indicative={"RES": 201.0, "NIFTY": 19960.0})
    b, record_ = book(), full_record(items=RESULTS)
    assert b.step(at(9, 6), q, record_) == []
    q.ind, q.open = {}, {"RES": 201.0, "NIFTY": 20004.0}  # NIFTY opens +0.02%
    (kind, sig), = b.step(at(9, 9), q, record_)
    assert (kind, sig.state, sig.checked, sig.early) == ("entered", OPEN, True, True)
    assert sig.note == "NIFTY stood at -0.20% before 09:07, a weak open, so no alert was sent; it opened +0.02%"


def test_results_short_needs_news_on() -> None:
    q = FakeQuotes({"RES": 200.0, "NIFTY": 20000.0}, indicative={"RES": 201.0, "NIFTY": 20010.0})
    b = book()
    assert b.step(at(9, 2), q, None) == [] and not b.signals


def test_a_gap_from_the_official_close_is_shown_but_not_counted() -> None:
    q = FakeQuotes({"AAA": 100.0, "RES": 200.0, "NIFTY": 20000.0},
                   indicative={"AAA": 96.5, "RES": 201.0, "NIFTY": 19990.0}, official={"AAA", "NIFTY"})
    items = [Filing("RES", NIGHT + 3600, "Financial Result Updates", "results", "NSE filings", True)]
    b = book()
    events = b.step(at(9, 2), q, full_record(items=items))
    by = {sig.rule: sig for _, sig in events}
    gap = by["gap_fade"]
    assert not gap.checked and "no 15:29 price recorded the session before for AAA" in gap.check_note
    assert not gap.base_1529 and record(gap)["base_1529"] is False
    res = by["results_short"]  # its weak-open filter reads NIFTY's gap, whose base is the official close here
    assert not res.checked and "for NIFTY" in res.check_note and "official close" in res.check_note
    assert res.base_1529  # RES's own base is its 15:29 price: only NIFTY's is missing


def test_only_the_days_five_largest_gaps_are_traded() -> None:
    prev = {f"S{n}": 100.0 for n in range(7)} | {"NIFTY": 20000.0}
    opening = {f"S{n}": 97.0 - n * 0.5 for n in range(7)} | {"NIFTY": 19900.0}  # gaps -3.0% to -6.0%
    q = FakeQuotes(prev, indicative=dict(opening))
    b = book()
    events = b.step(at(9, 2), q, full_record())
    assert [s.symbol for _, s in events] == ["S6", "S5", "S4", "S3", "S2"]  # a buzz for the best 5 only
    q.ind, q.open = {}, opening
    events = b.step(at(9, 9), q, full_record())
    assert [(k, s.symbol) for k, s in events if k == "entered"] == [("entered", f"S{n}") for n in (6, 5, 4, 3, 2)]
    left = {s.symbol: s for s in b.signals.values() if s.state == DROPPED}
    assert set(left) == {"S1", "S0"} and "not among the day's 5 largest gaps" in left["S1"].note


def test_results_shorts_are_the_five_most_traded() -> None:
    names = [f"R{n}" for n in range(6)]
    q = FakeQuotes({n: 200.0 for n in names} | {"NIFTY": 20000.0},
                   opening={n: 201.0 for n in names} | {"NIFTY": 20000.0},
                   values={n: 100.0 * (i + 1) for i, n in enumerate(names)})
    items = [Filing(n, NIGHT + 3600, "Integrated Filing- Financial", "results", "NSE filings", True) for n in names]
    b = book()
    events = b.step(at(9, 9), q, full_record(items=items))
    assert [s.symbol for k, s in events if k == "late"] == ["R5", "R4", "R3", "R2", "R1"]
    assert b.signals[("results_short", "R0")].state == DROPPED


# ----- exits and days ------------------------------------------------------------------------------------------------
def test_an_exit_with_no_price_is_missed_and_a_new_day_settles_yesterday() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, opening={"AAA": 96.0, "NIFTY": 19800.0})
    b = book()
    b.step(at(9, 9), q, full_record())
    (kind, sig), = b.step(at(15, 30), q, full_record())
    assert kind == "missed" and sig.state == MISSED and "no price for the 15:00-15:30 VWAP" in sig.note
    again = book()
    again.step(at(9, 9), q, full_record())
    q.path = {"AAA": lambda ts: 97.0}
    events = again.step(at(9, 0, day=DAY + 1), FakeQuotes({}), None)
    assert [k for k, _ in events] == ["missed"]  # no price for AAA at yesterday's exit
    third = book()
    third.step(at(9, 9), q, full_record())
    third.step(at(23, 0, day=DAY - 1), q, None)  # a clock that runs backwards is a new day too
    assert third.signals == {}


def test_a_day_left_early_is_closed_at_the_next_start_when_the_prices_are_there() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, opening={"AAA": 96.0, "NIFTY": 19800.0},
                   path={"AAA": lambda ts: 96.5})
    b = book()
    b.step(at(9, 9), q, full_record())
    events = b.step(at(9, 0, day=DAY + 1), q, None)
    assert kinds(events) == [("closed", "gap_fade", "AAA")] and b.day == DAY + 1 and b.signals == {}


def test_nothing_runs_on_a_holiday() -> None:
    christmas = (date(2026, 12, 25) - date(1970, 1, 1)).days
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, indicative={"AAA": 96.5, "NIFTY": 19840.0})
    b = book()
    assert b.step(at(9, 3, day=christmas), q, None) == [] and not b.signals


def test_rows_list_each_rule_in_order_with_dropped_last() -> None:
    q = FakeQuotes({"AAA": 100.0, "BBB": 100.0, "NIFTY": 20000.0},
                   indicative={"AAA": 96.5, "BBB": 95.0, "NIFTY": 19840.0})
    b = book()
    b.step(at(9, 2), q, full_record())
    q.ind = {"AAA": 96.5, "BBB": 99.0, "NIFTY": 19840.0}
    b.step(at(9, 3), q, full_record())
    assert [(s.symbol, s.state) for s in b.rows()] == [("AAA", "watch"), ("BBB", "dropped")]


# ----- the registered forward test ---------------------------------------------------------------------------------
def test_the_registered_fingerprints_are_pinned() -> None:
    """The fingerprints the registered forward test counts under (docs/signals-forward-test.md). A change to any rule
    parameter, the universe, the market minimum or the costs changes them: that is a new registration, not an edit."""
    assert RESEARCH_COST_BPS == 17.0 and REGISTERED_FROM == (date(2026, 12, 29) - date(1970, 1, 1)).days
    assert REGISTERED == {"results_short": "6e757d8e6fe7", "gap_fade": "1929c2496acb"}
    assert fingerprint("gap_fade", 17.0) == REGISTERED["gap_fade"]
    assert fingerprint("gap_fade", 17.04) == REGISTERED["gap_fade"]  # rounded to 0.1 bps, as the trades store it
    changed = {fingerprint("gap_fade", 17.3), fingerprint("gap_fade", 17.0, fno=False),
               fingerprint("gap_fade", 17.0, min_market=1), fingerprint("results_short", 17.0, fno=False)}
    assert len(changed) == 4 and not changed & set(REGISTERED.values())
    assert fingerprint("results_short", 17.0, min_market=1) == REGISTERED["results_short"]  # it reads no market gap


def test_an_entered_trade_carries_the_fingerprint_of_its_settings() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, opening={"AAA": 96.0, "NIFTY": 19800.0})
    registered = StrategyBook(lambda price: 17.0, weights={"ZZZ": 1.0})  # min_market as registered (20)
    registered.min_market = 1  # one stock makes this test's market: a changed setting, so not the registered print
    (_, sig), = registered.step(at(9, 9), q, full_record())
    assert sig.fingerprint == fingerprint("gap_fade", 17.0, min_market=1) != REGISTERED["gap_fade"]
    stored = record(sig)
    assert stored["bucket"] == "registered" and stored["settings_fingerprint"] == sig.fingerprint
    off = book()
    off.fno = False
    (_, sig), = off.step(at(9, 9), q, full_record())
    assert sig.fingerprint == fingerprint("gap_fade", 10.0, fno=False, min_market=1)


def test_tally_counts_only_registered_checked_trades_from_the_first_session() -> None:
    gap, res = REGISTERED["gap_fade"], REGISTERED["results_short"]
    day = REGISTERED_FROM
    rows = [{"rule": "gap_fade", "day": day, "settings_fingerprint": gap, "net_bps": 40.0, "checked": True,
             "early": True},
            {"rule": "gap_fade", "day": day + 1, "settings_fingerprint": gap, "net_bps": -20.0, "checked": True,
             "early": False},
            {"rule": "gap_fade", "day": day, "settings_fingerprint": gap, "net_bps": 90.0, "checked": False,
             "early": True},
            {"rule": "gap_fade", "day": day, "settings_fingerprint": gap, "net_bps": None, "checked": True,
             "early": True},
            {"rule": "gap_fade", "day": day, "settings_fingerprint": "0123456789ab", "net_bps": 300.0,
             "checked": True, "early": True},  # changed settings
            {"rule": "gap_fade", "day": day - 1, "settings_fingerprint": gap, "net_bps": -80.0, "checked": True,
             "early": True},  # before the first registered session
            {"rule": "gap_fade", "day": day - 5, "net_bps": 55.0, "checked": True, "early": True},  # the 0.18 app
            {"rule": "results_short", "day": day, "settings_fingerprint": gap, "net_bps": 31.0, "checked": True,
             "early": True},  # another rule's fingerprint is not this rule's
            {"rule": "order_fade", "day": day, "net_bps": 31.0, "checked": True, "early": True}]
    assert [standing(r) for r in rows[:8]] == ["counted", "counted", "unchecked", "counted", "changed", "before",
                                               "before", "changed"]
    out = tally(rows)
    g = out["gap_fade"]
    assert (g["n"], g["wins"], g["mean_bps"], g["se_bps"], g["uncounted"], g["total_bps"]) == (2, 1, 10.0, 30.0, 1,
                                                                                               20.0)
    assert g["early"] == {"n": 1, "mean_bps": 40.0, "se_bps": None} and g["fingerprint"] == gap
    assert g["changed"] == {"n": 1, "mean_bps": 300.0, "se_bps": None}
    assert g["before"] == {"n": 2, "mean_bps": -12.5, "se_bps": 67.5}
    r = out["results_short"]
    assert r["n"] == 0 and r["mean_bps"] is None and r["changed"]["n"] == 1 and r["fingerprint"] == res
    assert set(out) == {"results_short", "gap_fade"}  # the order-win fade is gone, and so are its rows
    assert mean_se([]) == {"mean_bps": None, "se_bps": None}
    unpriced = record(book().signals.get(("x", "y")) or _open_signal())
    assert unpriced["net_bps"] is None and unpriced["gross_bps"] is None


def _open_signal():
    from obscan.strategies import Signal

    return Signal("gap_fade", "AAA", DAY, 1, -3.0, -0.5, 100.0, 97.0, (), True, "", at(9, 2), True)


# ----- the price book's pre-open record and the feeds -------------------------------------------------------------
def test_price_book_keeps_the_indicative_price_and_the_auction_open() -> None:
    pb = PriceBook()
    pb.on_tick(Tick("UPX", at(8, 59), 100.0, prev_close=100.0))
    pb.on_tick(Tick("UPX", at(9, 3), 100.0, prev_close=100.0, iep=96.5))  # Upstox: the indicative price itself
    assert pb.indicative("UPX") == (96.5, at(9, 3))
    pb.on_tick(Tick("UPX", at(9, 8, 20), 96.0, prev_close=100.0))
    assert pb.opening("UPX") == (96.0, at(9, 8, 20))
    pb.on_tick(Tick("UPX", at(9, 30), 97.0, prev_close=100.0, open=95.0))  # set already: kept
    assert pb.opening("UPX") == (96.0, at(9, 8, 20))
    # Kite: the stated open is yesterday's until it moves during the pre-open
    pb.on_tick(Tick("KTE", at(8, 55), 50.0, prev_close=50.0, open=49.0))
    pb.on_tick(Tick("KTE", at(9, 1), 50.0, prev_close=50.0, open=49.0))
    assert pb.indicative("KTE") is None
    pb.on_tick(Tick("KTE", at(9, 4), 50.0, prev_close=50.0, open=48.6))
    assert pb.indicative("KTE") == (48.6, at(9, 4))
    # started after the open: a feed's stated open is the auction's
    pb.on_tick(Tick("LATE", at(10, 30), 51.0, prev_close=50.0, open=50.5))
    assert pb.opening("LATE") == (50.5, at(10, 30))
    pb.on_tick(Tick("LATE", at(15, 40), 52.0, prev_close=50.0, open=52.0))  # after the close: nothing
    assert pb.opening("LATE") == (50.5, at(10, 30))
    pb.on_tick(Tick("UPX", at(9, 3, day=DAY + 1), 97.0, prev_close=97.0))  # a new day forgets yesterday's
    assert pb.indicative("UPX") is None and pb.opening("UPX") is None


def test_book_quotes_serve_today_only_and_skip_indices() -> None:
    pb = PriceBook()
    for symbol in ("AAA", "NIFTY", "INDIAVIX"):
        pb.on_tick(Tick(symbol, at(9, 3), 100.0, prev_close=100.0, iep=99.0))
    pb.on_tick(Tick("AAA", at(9, 8, 30), 98.0, prev_close=100.0))
    q = BookQuotes(pb)
    assert q.stocks() == ["AAA"]
    assert q.prev_close("AAA") == 100.0 and q.indicative("AAA", at(9, 5)) == 99.0
    assert q.indicative("NIFTY", at(9, 5)) == 99.0 and q.opening("AAA", at(9, 9)) == 98.0
    assert q.indicative("AAA", at(9, 5, day=DAY + 1)) is None and q.opening("AAA", at(9, 9, day=DAY + 1)) is None
    assert q.at("AAA", at(9, 8, 40)) == 98.0 and q.indicative("ZZZ", at(9, 5)) is None


def test_book_quotes_read_gaps_from_the_1529_prices_where_recorded_and_skip_splits() -> None:
    pb = PriceBook()
    for symbol, prev in (("AAA", 99.0), ("BBB", 50.5), ("SPLIT", 20.0)):
        pb.on_tick(Tick(symbol, at(9, 1), 100.0, prev_close=prev))
    q = BookQuotes(pb, CloseRefs(DAY - 1, {"AAA": 100.0}, {"AAA": 75.0}), skip=["SPLIT"])
    assert q.stocks() == ["AAA", "BBB"]
    assert (q.prev_close("AAA"), q.ref_1529("AAA"), q.value_cr("AAA")) == (100.0, True, 75.0)
    assert (q.prev_close("BBB"), q.ref_1529("BBB"), q.value_cr("BBB")) == (50.5, False, None)
    bare = BookQuotes(pb)
    assert bare.value_cr("AAA") is None and not bare.ref_1529("AAA") and bare.prev_close("AAA") == 99.0


def test_price_book_keeps_the_last_price_before_1530_once_the_feed_streamed_at_1529() -> None:
    pb, monday = PriceBook(), DAY - 1
    pb.on_tick(Tick("AAA", at(14, 0, day=monday), 100.0, cum_volume=1_000_000, atp=100.0))  # Rs 10 crore so far
    pb.on_tick(Tick("BBB", at(9, 5, day=monday), 49.0))  # a pre-open price is not a traded one
    assert pb.close_refs(monday) is None  # the feed has not reached 15:29: those prices could be hours old
    pb.on_tick(Tick("BBB", at(15, 29, 20, day=monday), 50.0))
    pb.on_tick(Tick("AAA", at(15, 35, day=monday), 101.0))  # after the close: not the reference
    assert pb.close_refs(monday) == ({"AAA": 100.0, "BBB": 50.0}, {"AAA": 10.0})
    pb.on_tick(Tick("AAA", at(9, 16), 103.0))  # the next session: the day before's prices are kept apart
    assert pb.close_refs(monday) == ({"AAA": 100.0, "BBB": 50.0}, {"AAA": 10.0})
    assert pb.close_refs(DAY) is None


def test_price_book_vwap_from_traded_value_else_the_minutes_average() -> None:
    pb, start, end = PriceBook(), at(15, 0), at(15, 30)
    for ts, price, atp, volume in ((at(14, 59, 30), 100.0, 100.0, 1000), (at(15, 10), 102.0, 100.5, 2000),
                                   (at(15, 10, 40), 102.5, 100.6, 2500),  # the same minute: its last figures count
                                   (at(15, 29, 50), 101.0, 100.8, 3000), (at(15, 30, 5), 101.0, 100.9, 3100)):
        pb.on_tick(Tick("AAA", ts, price, cum_volume=volume, atp=atp))
    assert pb.vwap("AAA", start, end) == (pytest.approx(101.2), "vwap")  # (302,400 - 100,000) / 2,000
    for ts, price in ((at(14, 59), 10.0), (at(15, 5), 11.0), (at(15, 14), 12.0), (at(15, 20), 13.0)):
        pb.on_tick(Tick("IDX", ts, price))  # no volume: each minute's last price, averaged
    assert pb.vwap("IDX", start, end) == (pytest.approx((5 * 10 + 9 * 11 + 6 * 12 + 10 * 13) / 30), "minutes")
    pb.on_tick(Tick("LATE", at(15, 5), 5.0, cum_volume=10, atp=5.0))
    assert pb.vwap("LATE", start, end) is None and pb.vwap("NONE", start, end) is None


def test_kite_packets_state_the_days_open() -> None:
    quote = struct.pack(">IIIIIIIIIII", 2953217, 380000, 1, 1, 777, 0, 0, 379000, 0, 0, 375050)
    index = struct.pack(">IIIIIIII", 256265, 2600000, 0, 0, 2580000, 2590000, 0, at(9, 3))
    t = at(9, 3)
    assert kite.packet_to_tick(kite.parse_packet(quote), "TCS", t).open == 3790.0
    assert kite.packet_to_tick(kite.parse_packet(index), "NIFTY", t).open == 25800.0
    assert kite.packet_to_tick(kite.parse_packet(struct.pack(">II", 1, 5)), "Y", t).open is None


def test_upstox_auction_ticks_carry_the_indicative_price_at_the_messages_time() -> None:
    now_ms = at(9, 3) * 1000
    yesterday_ms = at(15, 29, day=DAY - 1) * 1000
    ltpc = (pw.enc_double(1, 100.0) + pw.enc_varint(2, yesterday_ms) + pw.enc_double(4, 100.0)
            + pw.enc_bytes(5, pw.enc_double(1, 96.5)))
    tick = upstox.feed_to_tick("X", pw.parse(pw.enc_bytes(1, ltpc)), now_ms)
    assert tick.iep == 96.5 and tick.ts == at(9, 3)
    plain = pw.enc_double(1, 100.0) + pw.enc_varint(2, yesterday_ms)
    normal = upstox.feed_to_tick("X", pw.parse(pw.enc_bytes(1, plain)), now_ms)
    assert normal.iep is None and normal.ts == at(15, 29, day=DAY - 1)
