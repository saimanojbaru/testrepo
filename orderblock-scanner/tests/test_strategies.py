"""The three paper strategies: the rules, the day's timeline from the pre-open to the exits, and the tally."""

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
    BookQuotes,
    Filing,
    Filings,
    StrategyBook,
    gap_side,
    hhmm,
    index_gap,
    is_session,
    mean_se,
    prev_session_close,
    record,
    result_bps,
    tally,
)
from obscan.timeutil import day_start_utc

DAY = (date(2026, 12, 29) - date(1970, 1, 1)).days  # a Tuesday
NIGHT = prev_session_close(DAY)                       # Monday 15:30


def at(hh: int, mm: int, ss: int = 0, day: int = DAY) -> int:
    return day_start_utc(day) + hh * 3600 + mm * 60 + ss


class FakeQuotes:
    def __init__(self, prev: dict[str, float], indicative: dict[str, float] | None = None,
                 opening: dict[str, float] | None = None,
                 path: dict[str, Callable[[int], float | None]] | None = None) -> None:
        self.prev, self.ind, self.open, self.path = prev, indicative or {}, opening or {}, path or {}

    def stocks(self) -> list[str]:
        return [s for s in self.prev if s != "NIFTY"]

    def prev_close(self, symbol: str) -> float | None:
        return self.prev.get(symbol)

    def indicative(self, symbol: str, now: int) -> float | None:
        return self.ind.get(symbol)

    def opening(self, symbol: str, now: int) -> float | None:
        return self.open.get(symbol)

    def at(self, symbol: str, ts: int) -> float | None:
        fn = self.path.get(symbol)
        return fn(ts) if fn else None


def full_record(start: int = NIGHT - 60, end: int | None = None, items: list[Filing] | None = None) -> Filings:
    return Filings(items or [], covered=(start, at(9, 0) if end is None else end))


def book(weights: dict[str, float] | None = None) -> StrategyBook:
    return StrategyBook(lambda price: 10.0, weights={"ZZZ": 1.0} if weights is None else weights)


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


def test_gap_side_needs_the_band_and_nifty_the_same_way() -> None:
    assert gap_side(-3.5, -0.8, False) == 1        # a gap down with NIFTY down: buy it
    assert gap_side(2.4, 0.6, False) == -1          # a gap up with NIFTY up: sell it
    assert gap_side(-3.5, 0.4, False) is None       # against NIFTY
    assert gap_side(-3.5, 0.0, False) is None       # NIFTY flat
    assert gap_side(-3.5, None, False) is None      # NIFTY not known
    assert gap_side(-1.9, -0.8, False) is None and gap_side(-8.5, -0.8, False) is None
    assert gap_side(-2.5, -0.8, True) is None and gap_side(-3.0, -0.8, True) == 1  # NIFTY 50 stocks: 3-8%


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
    assert b.preopen_seen and b.nifty == (-0.8, "index")
    assert kinds(b.step(at(9, 2), q, record_)) == [("new", "gap_fade", "AAA")]
    assert b.step(at(9, 3), q, record_) == []  # once
    q.ind, q.open = {}, {"AAA": 96.0, "NIFTY": 19800.0}
    assert b.step(at(9, 8, 30), q, record_) == []  # the auction is still settling
    (kind, entered), = b.step(at(9, 9), q, record_)
    assert kind == "entered" and (entered.state, entered.entry, entered.gap_pct, entered.cost_bps) == (OPEN, 96.0,
                                                                                                       -4.0, 10.0)
    assert entered.entry_ts == at(9, 8)
    q.path = {"AAA": lambda ts: 97.0 if ts < at(15, 15) else None}
    assert b.step(at(15, 14), q, record_) == []
    (kind, closed), = b.step(at(15, 15), q, record_)
    assert kind == "closed" and (closed.state, closed.exit, closed.exit_ts) == (CLOSED, 97.0, at(15, 15))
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


def test_gaps_are_shown_but_not_counted_when_the_night_could_not_be_checked() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, indicative={"AAA": 96.5, "NIFTY": 19840.0})
    late_start = book()
    late_start.step(at(9, 2), q, full_record(start=NIGHT + 7200))
    sig = late_start.signals[("gap_fade", "AAA")]
    assert not sig.checked and "does not cover the whole night" in sig.check_note and "Dec 17:30" in sig.check_note
    no_record = book()
    no_record.step(at(9, 2), q, Filings([], None))
    assert "no NSE filing record" in no_record.signals[("gap_fade", "AAA")].check_note
    stalled = book()  # the record began in time, but its reads stopped before 09:00
    stalled.step(at(9, 2), q, full_record(end=at(8, 40)))
    assert "does not reach 09:00 (last read 29 Dec 08:40)" in stalled.signals[("gap_fade", "AAA")].check_note
    news_off = book()
    news_off.step(at(9, 2), q, None)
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


def test_without_any_nifty_price_the_auction_rules_wait_until_0920() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, opening={"AAA": 99.5})
    results = Filing("AAA", NIGHT + 7200, "Financial Result Updates", "results", "NSE filings", True)
    b = book()
    assert b.step(at(9, 9), q, full_record(items=[results])) == [] and not b.locked
    (kind, sig), = b.step(at(9, 20), q, full_record(items=[results]))
    assert b.locked and b.nifty == (None, None) and (kind, sig.rule) == ("late", "results_short")


def test_nifty_from_its_members_unlocks_the_auction_rules() -> None:
    q = FakeQuotes({"AAA": 100.0, "M1": 10.0, "NIFTY": 20000.0}, opening={"AAA": 96.0, "M1": 9.9})
    b = book(weights={"M1": 1.0})
    (kind, sig), = b.step(at(9, 9), q, full_record())
    assert b.nifty == (-1.0, "members") and (kind, sig.rule, sig.side) == ("late", "gap_fade", 1)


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
    q.path = {"RES": lambda ts: 198.0}
    (kind, sig), = b.step(at(15, 20), q, record_)
    assert kind == "closed" and result_bps(sig, sig.exit)[0] == pytest.approx(149.3, abs=0.1)


def test_results_short_needs_news_on() -> None:
    q = FakeQuotes({"RES": 200.0, "NIFTY": 20000.0}, indicative={"RES": 201.0, "NIFTY": 20010.0})
    b = book()
    assert b.step(at(9, 2), q, None) == [] and not b.signals


# ----- order-win fade -----------------------------------------------------------------------------------------------
def test_order_fade_sells_a_jump_after_an_order_win_at_0916_and_buys_back_at_1000() -> None:
    q = FakeQuotes({"GRSE": 100.0, "FLAT": 100.0, "NOWIN": 100.0, "NIFTY": 20000.0},
                   opening={"GRSE": 104.0, "FLAT": 101.5, "NOWIN": 106.0, "NIFTY": 20100.0})
    items = [Filing("GRSE", NIGHT + 6 * 3600, "Bagging/Receiving of orders/contracts", "order", "NSE filings", True),
             Filing("FLAT", NIGHT + 3600, "FLAT wins a Rs 500 crore order", "order", "ET Markets", False)]
    b, record_ = book(), full_record(items=items, end=at(9, 15))
    events = b.step(at(9, 9), q, record_)
    # FLAT is only 1.0 point ahead of NIFTY's +0.5%; NOWIN has no win, but its +6% with no filing is a gap fade
    assert kinds(events) == [("late", "gap_fade", "NOWIN"), ("new", "order_fade", "GRSE")]
    sig = events[1][1]
    assert (sig.side, sig.gap_pct, sig.nifty_pct, sig.early) == (-1, 4.0, 0.5, True)
    assert b.step(at(9, 12), q, record_) == []
    q.path = {"GRSE": lambda ts: 103.5 if ts < at(9, 16) else 102.5}
    assert kinds(b.step(at(9, 16), q, record_)) == [("entered", "order_fade", "GRSE")] and b.orders_done
    assert b.step(at(9, 17), q, record_) == []
    entered = b.signals[("order_fade", "GRSE")]
    assert (entered.state, entered.entry, entered.entry_ts) == (OPEN, 103.5, at(9, 16))
    (kind, closed), = b.step(at(10, 0), q, record_)
    assert kind == "closed" and closed.exit == 102.5 and result_bps(closed, 102.5)[0] == pytest.approx(96.6, abs=0.1)


def test_order_fade_found_after_0916_is_late_and_missed_without_a_0916_price() -> None:
    q = FakeQuotes({"GRSE": 100.0, "NIFTY": 20000.0}, opening={"GRSE": 104.0, "NIFTY": 20100.0})
    items = [Filing("GRSE", NIGHT + 3600, "Bagging/Receiving of orders/contracts", "order", "NSE filings", True)]
    b = book()
    events = b.step(at(10, 30), q, full_record(items=items, end=at(10, 30)))
    assert kinds(events) == [("late", "order_fade", "GRSE"), ("missed", "order_fade", "GRSE")]
    assert events[1][1].state == MISSED and "09:16" in events[1][1].note


# ----- exits and days ------------------------------------------------------------------------------------------------
def test_an_exit_with_no_price_is_missed_and_a_new_day_settles_yesterday() -> None:
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, opening={"AAA": 96.0, "NIFTY": 19800.0})
    b = book()
    b.step(at(9, 9), q, full_record())
    (kind, sig), = b.step(at(15, 15), q, full_record())
    assert kind == "missed" and "15:15" in sig.note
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


# ----- tally ---------------------------------------------------------------------------------------------------------
def test_tally_counts_checked_trades_and_the_early_ones_apart() -> None:
    rows = [{"rule": "gap_fade", "net_bps": 40.0, "checked": True, "early": True},
            {"rule": "gap_fade", "net_bps": -20.0, "checked": True, "early": False},
            {"rule": "gap_fade", "net_bps": 90.0, "checked": False, "early": True},
            {"rule": "gap_fade", "net_bps": None, "checked": True, "early": True},
            {"rule": "order_fade", "net_bps": 31.0, "checked": True, "early": True}]
    out = tally(rows)
    gap = out["gap_fade"]
    assert (gap["n"], gap["wins"], gap["mean_bps"], gap["se_bps"], gap["uncounted"], gap["total_bps"]) == (
        2, 1, 10.0, 30.0, 1, 20.0)
    assert gap["early"] == {"n": 1, "mean_bps": 40.0, "se_bps": None}
    assert out["results_short"]["n"] == 0 and out["results_short"]["mean_bps"] is None
    assert out["order_fade"]["mean_bps"] == 31.0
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
