"""The live tracker on each Events item: the clock since the news and each linked stock's move since, measured
from the last price before the news; for news while the market was shut, from the close before it."""

from __future__ import annotations

import asyncio
import urllib.parse
from dataclasses import replace
from datetime import datetime

from obscan import news
from obscan.config import ScannerConfig
from obscan.controller import TRACK_KEYS_MAX, ApiError, Controller
from obscan.drivers import PriceBook
from obscan.feeds.simulator import SimulatedFeed
from obscan.models import Tick
from obscan.news import HEADLINE, NewsItem, find_symbols
from obscan.newsdesk import NewsBook, NewsDesk, news_text
from obscan.newstrack import (
    MAX_PATHS,
    PRE_MIN,
    SLOTS,
    NewsTracker,
    clock_text,
    news_time,
    next_open,
    track_text,
)
from obscan.timeutil import IST

CRUDE = "Crude oil falls 3% as OPEC+ agrees to raise output"  # fuel retailers likely helped: BPCL IOC HINDPETRO


def ist(y: int, mo: int, d: int, h: int, mi: int, s: int = 0) -> int:
    return int(datetime(y, mo, d, h, mi, s, tzinfo=IST).timestamp())


def item(title: str = CRUDE, published: int | None = None, recorded: int | None = None, key: str = "k1") -> NewsItem:
    recorded = recorded if recorded is not None else ist(2026, 12, 24, 10, 0, 50)
    return NewsItem(key, "et", HEADLINE, title, "", "", published, symbols=find_symbols(title), recorded=recorded)


def feed(book: PriceBook, symbol: str, prices: dict[tuple[int, int], float], prev: float,
         day: tuple[int, int, int] = (2026, 12, 24)) -> None:
    """One tick a minute, 30 seconds in, at each (hour, minute)'s price."""
    for (h, mi), price in sorted(prices.items()):
        book.on_tick(Tick(symbol, ist(*day, h, mi, 30), price, prev_close=prev))


def morning() -> PriceBook:
    """BPCL flat at 99.9 to 09:44, 100 from 09:45 to 09:59 (the minute before the news at 10:00:30), then up to 101
    by 10:20; NIFTY 26,000 to 26,026; IOC has no price."""
    book = PriceBook()
    bpcl = {(9, m): 99.9 for m in range(40, 45)} | {(9, m): 100.0 for m in range(45, 60)}
    bpcl |= {(10, m): 100.0 + 0.05 * m for m in range(0, 21)}
    feed(book, "BPCL", bpcl, prev=100.0)
    nifty = {(9, m): 26000.0 for m in range(40, 60)} | {(10, m): 26000.0 + 1.3 * m for m in range(0, 21)}
    feed(book, "NIFTY", nifty, prev=25974.0)
    return book


# ----- when the news came, and when the market can next react -------------------------------------------------
def test_the_news_time_is_the_sources_own_unless_it_gave_none_or_one_after_the_app_got_it():
    got = ist(2026, 12, 24, 10, 0, 50)
    assert news_time(item(published=ist(2026, 12, 24, 10, 0, 30), recorded=got)) == ist(2026, 12, 24, 10, 0, 30)
    assert news_time(item(published=None, recorded=got)) == got
    assert news_time(item(published=got + 300, recorded=got)) == got  # a clock ahead of the app's is not believed


def test_the_next_open_is_the_next_weekday_at_9_15():
    assert next_open(ist(2026, 12, 24, 8, 0)) == ist(2026, 12, 24, 9, 15)      # Thursday, before the open
    assert next_open(ist(2026, 12, 24, 18, 0)) == ist(2026, 12, 25, 9, 15)     # Thursday evening: Friday
    assert next_open(ist(2026, 12, 25, 16, 0)) == ist(2026, 12, 28, 9, 15)     # Friday: Monday
    assert next_open(ist(2026, 12, 26, 11, 0)) == ist(2026, 12, 28, 9, 15)     # Saturday: Monday


def test_clock_text_counts_minutes_hours_and_days():
    assert clock_text(272) == "4:32" and clock_text(3872) == "1:04:32" and clock_text(-5) == "0:00"
    assert clock_text(2 * 86400 + 3 * 3600 + 59) == "2 d 3 h"


# ----- news in market hours ----------------------------------------------------------------------------------
def test_a_stock_is_measured_from_the_minute_before_the_news_with_the_15_minutes_before_and_the_market():
    book = morning()
    tracker = NewsTracker(lambda: book)
    now = ist(2026, 12, 24, 10, 20, 40)
    t = tracker.track(item(published=ist(2026, 12, 24, 10, 0, 30)), now)
    assert t["t0"] == ist(2026, 12, 24, 10, 0, 30) and t["basis"] == "source" and t["feed"] == "live"
    bpcl = t["stocks"][0]
    assert bpcl["symbol"] == "BPCL" and bpcl["since"] == 100.0 and bpcl["pre"] == 10.0 and bpcl["day"] == 100.0
    assert bpcl["effect"] == 1 and bpcl["state"] == "moved"  # crude down: fuel retailers likely helped
    path = bpcl["path"]
    assert path["mark"] == PRE_MIN and path["slots"] == SLOTS and path["values"][PRE_MIN] == 0.0
    assert path["values"][0] == -10.0  # 09:44, the 15 minutes before
    assert path["values"][PRE_MIN + 1] == 0.0 and path["values"][-1] == 100.0 and len(path["values"]) == PRE_MIN + 22
    assert t["market"] == {"symbol": "NIFTY", "since": 10.0, "day": 20.0}
    assert set(t["moves"]) == {"BPCL"}  # IOC and HINDPETRO have no price; the market is not a May move line
    line = track_text(t, now)
    assert line.startswith("out 20:10 · BPCL +1.00% since (15 min before +0.10%)") and "market NIFTY +0.10%" in line


def test_a_small_move_is_flat_and_a_stock_without_a_price_from_before_the_news_has_no_since():
    book = morning()
    tracker = NewsTracker(lambda: book)
    early = tracker.track(item(published=ist(2026, 12, 24, 10, 0, 30)), ist(2026, 12, 24, 10, 1, 0))
    late_book = PriceBook()
    feed(late_book, "BPCL", {(11, m): 101.0 for m in range(30, 40)}, prev=100.0)
    late = NewsTracker(lambda: late_book).track(item(published=ist(2026, 12, 24, 10, 0, 30)),
                                                ist(2026, 12, 24, 11, 40))
    assert early["stocks"][0]["state"] == "moved"  # the record already holds 10:20: the snapshot is the book's
    assert late["stocks"][0]["since"] is None and late["stocks"][0]["state"] == "no ref"
    assert late["stocks"][0]["day"] == 100.0 and late["moves"]["BPCL"]["since"] is None
    flat_book = PriceBook()
    feed(flat_book, "BPCL", {(9, m): 100.0 for m in range(40, 60)} | {(10, m): 100.1 for m in range(0, 5)}, prev=99.0)
    flat = NewsTracker(lambda: flat_book).track(item(published=ist(2026, 12, 24, 10, 0, 30)),
                                                ist(2026, 12, 24, 10, 5))
    assert flat["stocks"][0]["since"] == 10.0 and flat["stocks"][0]["state"] == "flat"


def test_an_item_out_before_the_app_read_it_without_a_time_from_its_source_has_no_since():
    book = morning()
    old = replace(item(published=None, recorded=ist(2026, 12, 24, 10, 0, 50)), backlog=True)
    t = NewsTracker(lambda: book).track(old, ist(2026, 12, 24, 10, 20, 40))
    assert t["t0"] == old.recorded and t["basis"] == "app"  # the clock runs from when the app got it, and says so
    assert t["stocks"][0]["since"] is None and t["stocks"][0]["state"] == "no ref"  # the news may be hours older
    assert t["stocks"][0]["day"] == 100.0
    dated = replace(old, published=ist(2026, 12, 24, 10, 0, 30))
    assert NewsTracker(lambda: book).track(dated, ist(2026, 12, 24, 10, 20, 40))["stocks"][0]["since"] == 100.0


def test_the_price_before_the_news_is_kept_after_the_record_has_moved_on():
    book = morning()
    tracker = NewsTracker(lambda: book)
    it = item(published=ist(2026, 12, 24, 10, 0, 30))
    tracker.capture([it], ist(2026, 12, 24, 10, 20, 40))
    feed(book, "BPCL", {(11, m): 102.0 for m in range(0, 60)} | {(12, m): 102.0 for m in range(0, 30)}, prev=100.0)
    t = tracker.track(it, ist(2026, 12, 24, 12, 30))
    assert t["stocks"][0]["since"] == 200.0  # still from 100, the 09:59 price the record no longer holds
    assert t["stocks"][0]["path"]["values"][-1] == 100.0  # the path's hour ended at 11:00 and stays as it was


def test_news_in_the_opening_minute_is_measured_from_the_close_before():
    book = PriceBook()
    feed(book, "BPCL", {(9, 15): 100.4, (9, 16): 100.6}, prev=100.0)
    t = NewsTracker(lambda: book).track(item(published=ist(2026, 12, 24, 9, 15, 5)), ist(2026, 12, 24, 9, 17))
    assert t["stocks"][0]["since"] == 60.0 and t["stocks"][0]["pre"] is None


# ----- news while the market was shut ------------------------------------------------------------------------
def test_news_after_the_close_waits_for_the_next_open_and_is_measured_from_the_close_before_it():
    book = PriceBook()
    feed(book, "BPCL", {(15, m): 100.0 for m in range(20, 30)}, prev=99.0)  # Thursday's close: 100
    tracker = NewsTracker(lambda: book)
    evening = item(published=ist(2026, 12, 24, 18, 0), recorded=ist(2026, 12, 24, 18, 0, 20))
    t = tracker.track(evening, ist(2026, 12, 24, 20, 0))
    assert t["feed"] == "shut" and t["opens"] == ist(2026, 12, 25, 9, 15)
    assert t["stocks"][0]["state"] == "waits" and t["stocks"][0]["since"] is None
    assert "from the open" in track_text(t, ist(2026, 12, 24, 20, 0))
    feed(book, "BPCL", {(9, 15): 100.8, (9, 16): 101.0, (9, 17): 101.5}, prev=100.0, day=(2026, 12, 25))
    t = tracker.track(evening, ist(2026, 12, 25, 9, 18))
    bpcl = t["stocks"][0]
    assert t["feed"] == "live" and bpcl["since"] == 150.0 and bpcl["pre"] is None and bpcl["state"] == "moved"
    values = bpcl["path"]["values"]
    assert values[:PRE_MIN] == [None] * PRE_MIN and values[PRE_MIN] == 0.0 and values[PRE_MIN + 1:] == [80.0, 100.0,
                                                                                                        150.0]


def test_a_day_later_without_the_close_before_the_news_the_tracker_says_so():
    book = PriceBook()
    feed(book, "BPCL", {(10, 0): 103.0}, prev=102.0, day=(2026, 12, 28))  # Monday; the news came Thursday evening
    t = NewsTracker(lambda: book).track(item(published=ist(2026, 12, 24, 18, 0), recorded=ist(2026, 12, 24, 18, 1)),
                                         ist(2026, 12, 28, 10, 1))
    assert t["stocks"][0]["state"] == "no ref" and t["stocks"][0]["since"] is None


# ----- the feed, practice, many stocks, forgetting --------------------------------------------------------------
def test_the_feed_state_is_live_stale_shut_or_none():
    book = morning()
    tracker = NewsTracker(lambda: book)
    assert tracker.feed_state(ist(2026, 12, 24, 10, 21))["feed"] == "live"
    assert tracker.feed_state(ist(2026, 12, 24, 10, 40))["feed"] == "stale"
    assert tracker.feed_state(ist(2026, 12, 24, 16, 0)) == {"feed": "shut", "opens": ist(2026, 12, 25, 9, 15)}
    off = NewsTracker(lambda: None)
    assert off.feed_state(0) == {"feed": "none", "opens": None}
    bare = off.track(item(), ist(2026, 12, 24, 10, 1))
    assert bare["stocks"] == [] and bare["moves"] == {} and bare["basis"] == "app"
    off.capture([item()], 0)  # nothing to read: no error


def test_practice_items_are_tracked_from_their_arrival_on_the_practice_feeds_clock():
    book = PriceBook()
    feed(book, "BPCL", {(10, 0): 100.0}, prev=100.0, day=(2026, 1, 1))
    tracker = NewsTracker(lambda: book, practice=True)
    it = item(published=ist(2026, 12, 24, 10, 0), recorded=ist(2026, 12, 24, 10, 0))  # made-up times
    tracker.capture([it], ist(2026, 12, 24, 10, 0))
    feed(book, "BPCL", {(10, 1): 100.3, (10, 2): 100.5}, prev=100.0, day=(2026, 1, 1))
    t = tracker.track(it, ist(2026, 12, 24, 10, 1))
    assert t["feed"] == "live" and t["stocks"][0]["since"] == 50.0 and t["basis"] == "app"
    assert tracker.feed_state(ist(2026, 12, 24, 23, 0))["feed"] == "live"  # practice prices run at any hour
    feed(book, "BPCL", {(9, 15): 98.0, (9, 16): 98.5}, prev=100.5, day=(2026, 1, 2))  # the practice feed's next day
    t = tracker.track(it, ist(2026, 12, 24, 10, 2))
    assert t["stocks"][0]["since"] == 0.0 and tracker.arrived[it.key] == ist(2026, 1, 2, 9, 16, 30)
    assert t["stocks"][0]["path"]["values"] == [None] * (PRE_MIN - 1) + [-50.8, 0.0]  # again, from that day only


def test_an_item_with_many_stocks_paths_the_strongest_and_prices_them_all():
    book = PriceBook()
    names = ("TCS", "INFY", "WIPRO", "HCLTECH", "TECHM")
    for sym in names:
        feed(book, sym, {(9, m): 100.0 for m in range(40, 60)} | {(10, 1): 101.0}, prev=100.0)
    it = item("Rupee falls to record low against the dollar", published=ist(2026, 12, 24, 10, 0, 30))
    t = NewsTracker(lambda: book).track(it, ist(2026, 12, 24, 10, 2))
    assert len(t["stocks"]) == MAX_PATHS and len(t["moves"]) >= 4
    assert all(m["since"] == 100.0 for m in t["moves"].values())


def test_items_that_left_the_list_are_forgotten():
    book = morning()
    tracker = NewsTracker(lambda: book)
    tracker.capture([item(key="a"), item(key="b")], ist(2026, 12, 24, 10, 20))
    assert {k[0] for k in tracker.anchors} == {"a", "b"}
    tracker.prune(["b"])
    assert {k[0] for k in tracker.anchors} == {"b"} and {k[0] for k in tracker.paths} <= {"b"}


# ----- on the desk, in Telegram and on the API ----------------------------------------------------------------
def test_the_desk_puts_the_tracker_on_each_row_its_own_message_and_telegram():
    book = morning()
    clock = ist(2026, 12, 24, 10, 20, 40)
    desk = NewsDesk(NewsBook(None, started=0), [news.ET_MARKETS], "live", clock=lambda: clock,
                    tracker=NewsTracker(lambda: book))
    it = item(published=ist(2026, 12, 24, 10, 0, 30))
    desk.book.record([it], clock, reading_since=0)
    row = desk.update([it])["items"][0]
    assert row["track"]["stocks"][0]["since"] == 100.0 and row["moves"]["BPCL"]["since"] == 100.0
    assert "moves" not in row["track"]
    assert row["track"]["stocks"][0]["path"] is None  # the list leaves the paths out: the screen's refresh has them
    msg = desk.track_message()
    assert msg["type"] == "news_track" and msg["feed"] == "live" and set(msg["items"]) == {it.key}
    assert msg["items"][it.key]["stocks"][0]["path"]["values"][-1] == 100.0
    assert set(desk.track_message([it.key, "gone"])["items"]) == {it.key}  # the rows a screen names
    assert desk.track_message(["gone"])["items"] == {} and desk.track_message([])["items"] == {}
    text = news_text({**desk.message(), "now": clock})
    assert "   live: out 20:10 · BPCL +1.00% since" in text
    desk.track(clock)
    assert (it.key, "BPCL") in desk.tracker.anchors


def test_a_desk_without_a_tracker_shows_the_clock_only():
    desk = NewsDesk(NewsBook(None, started=0), [news.ET_MARKETS], "live", clock=lambda: ist(2026, 12, 24, 10, 0))
    row = desk.update([item()])["items"][0]
    assert row["track"] is None and row["moves"] == {}
    assert desk.track_message()["items"] == {} and desk.track_message()["feed"] == "none"
    desk.track(0)  # no tracker: nothing to do


def test_the_tracker_route_answers_with_or_without_news():
    def sim_factory():
        return SimulatedFeed.market(speed=60, warmup_days=1)

    async def body():
        quiet = Controller()
        await quiet.start()
        off = await quiet.dispatch("GET", "/api/news/track")
        await quiet.stop()
        named = too_many = None
        practice = Controller(feed_factory=sim_factory, cfg=ScannerConfig(), alert_score=50, news_mode="sample")
        await practice.start()
        practice.news.get = lambda url, validators=None: None
        for _ in range(200):
            msg = await practice.dispatch("GET", "/api/news/track")
            if msg["items"]:
                break
            await asyncio.sleep(0.1)
        key = next(iter(msg["items"]), "none")
        named = await practice.dispatch("GET", "/api/news/track?" + urllib.parse.urlencode({"keys": f"{key}\ngone"}))
        try:
            await practice.dispatch("GET", "/api/news/track?" + urllib.parse.urlencode(
                {"keys": "\n".join(f"k{i}" for i in range(TRACK_KEYS_MAX + 1))}))
        except ApiError as exc:
            too_many = exc.status
        await practice.stop()
        return off, msg, named, key, too_many

    off, msg, named, key, too_many = asyncio.run(body())
    assert off == {"type": "news_track", "mode": "off", "now": off["now"], "feed": "none", "opens": None, "items": {}}
    assert msg["mode"] == "sample" and msg["feed"] == "live" and msg["items"]
    assert all(t["t0"] and "moves" in t for t in msg["items"].values())
    assert set(named["items"]) == {key} and too_many == 400
