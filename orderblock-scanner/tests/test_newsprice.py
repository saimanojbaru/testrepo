"""The News tab's price check (obscan.newsprice): the price of a named stock from 2 minutes before the app got an
item to 30 minutes after, per source how often the news came first, and the three new outlet feeds."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime

import pytest

from obscan import news
from obscan.costs import charges
from obscan.drivers import PriceBook
from obscan.models import Bar
from obscan.news import NewsItem, find_symbols, parse_rss
from obscan.newsdesk import NewsBook, NewsDesk, item_row, news_text, price_text
from obscan.newsprice import (
    CLOSED,
    LATE_SEC,
    MISSED,
    NO_PRICE,
    OFF_FEED,
    OK,
    SETTLE_SEC,
    WAITING,
    NewsPrices,
    PriceCheck,
    _check_from,
    cost_bps,
    in_market,
)
from obscan.settings import NEWS_SOURCES, Settings, from_dict
from obscan.timeutil import to_epoch

T0 = to_epoch(datetime(2026, 12, 23, 10, 0, 0))  # a Wednesday, 10:00 Indian time
DUE = T0 + 1800 + SETTLE_SEC


class Book:
    """Prices by offset from T0: each instrument steps to a new level at the offsets given."""

    def __init__(self, paths: dict[str, dict[int, float]], t0: int = T0) -> None:
        self.paths, self.t0 = paths, t0

    def at(self, symbol: str, ts: int) -> float | None:
        path = self.paths.get(symbol)
        if not path:
            return None
        steps = [p for off, p in sorted(path.items()) if off <= ts - self.t0]
        return steps[-1] if steps else None

    def has(self, symbol: str) -> bool:
        return symbol in self.paths


def item(key: str = "cnbc:1", symbols: tuple[str, ...] = ("INFY",), recorded: int = T0, backlog: bool = False,
         source: str = "cnbc") -> NewsItem:
    return NewsItem(key, source, news.HEADLINE, "A made-up headline", "", "", recorded - 30, None, symbols, recorded,
                    backlog)


RISE_AFTER = {-120: 1000.0, 0: 1001.0, 120: 1003.0, 300: 1004.0, 600: 1006.0, 1800: 1010.0}
RISE_BEFORE = {-120: 1000.0, 0: 1008.0, 120: 1009.0, 1800: 1010.0}
FLAT = {-120: 1000.0}


# ----- the price record ------------------------------------------------------------------------------------
@pytest.mark.unit
def test_price_book_gives_the_last_price_in_or_before_a_minute_and_nothing_stale_or_before_its_record():
    book = PriceBook()
    start = T0 - 600
    for i, price in enumerate((100.0, 101.0, 102.0)):
        book.on_bar(Bar("INFY", start + 60 * i, 1, price, price, price, price, 1000))
    # a bar's close is filed at its end: the 10:50-10:51 bar's close is the price at 10:51
    assert book.at("INFY", start + 60) == 100.0 and book.at("INFY", start + 179) == 101.0
    assert book.at("INFY", start + 59) is None  # before the record begins
    assert book.at("INFY", start + 180 + 9 * 60) == 102.0 and book.at("INFY", start + 180 + 11 * 60) is None  # stale
    assert book.at("TCS", start + 120) is None and book.has("INFY") and not book.has("TCS")


@pytest.mark.unit
def test_market_window_must_sit_inside_a_weekday_session():
    assert in_market(T0)
    assert not in_market(to_epoch(datetime(2026, 12, 23, 9, 16)))   # 2 minutes before is before the open
    assert in_market(to_epoch(datetime(2026, 12, 23, 9, 17)))
    assert not in_market(to_epoch(datetime(2026, 12, 23, 15, 1)))   # 30 minutes after is past the close
    assert in_market(to_epoch(datetime(2026, 12, 23, 15, 0)))
    assert not in_market(to_epoch(datetime(2026, 12, 26, 10, 0)))   # a Saturday
    assert not in_market(to_epoch(datetime(2026, 12, 27, 10, 0)))   # a Sunday


@pytest.mark.unit
def test_costs_are_a_round_trip_with_slippage_by_kind_of_instrument():
    value = 500_000.0
    cash = charges("cash", value, value) / value * 1e4
    fut = charges("futures", value, value) / value * 1e4
    assert cost_bps("INFY", value) == pytest.approx(cash + 6)         # a Nifty 50 stock: 3 bps a side
    assert cost_bps("PAYTM", value) == pytest.approx(cash + 10)       # any other stock: 5 bps a side
    assert cost_bps("NIFTY", value) == pytest.approx(fut + 2)         # an index: its futures, 1 bp a side


@pytest.mark.unit
def test_a_move_after_the_item_counts_as_news_first_and_the_rest_is_measured_against_costs():
    rec = NewsPrices(None, lambda: Book({"INFY": RISE_AFTER}))
    it = item()
    assert rec.check([it], DUE - 1) == [] and rec.for_item(it, DUE - 1) == [{"symbol": "INFY", "status": WAITING,
                                                                              "due": DUE}]
    assert rec.check([it], DUE) == ["cnbc:1"]
    row = rec.for_item(it, DUE)[0]
    assert row["status"] == OK and row["before"] == pytest.approx(10.0) and row["after"] == pytest.approx(89.9, abs=.1)
    assert row["left"] == pytest.approx(69.8, abs=.1) and row["moved"] and row["first"] and row["beat"]
    assert rec.check([it], DUE + 60) == []  # each tag is checked once


@pytest.mark.unit
def test_a_move_before_the_item_is_price_first_and_a_small_one_is_no_move():
    rec = NewsPrices(None, lambda: Book({"INFY": RISE_BEFORE, "TCS": FLAT}))
    rec.check([item(symbols=("INFY", "TCS"))], DUE)
    infy, tcs = rec.for_item(item(symbols=("INFY", "TCS")), DUE)
    assert infy["moved"] and not infy["first"] and infy["before"] == pytest.approx(80.0)
    assert not tcs["moved"] and not tcs["first"] and not tcs["beat"] and tcs["after"] == 0.0


@pytest.mark.unit
def test_only_fresh_named_live_items_are_checked_and_each_gets_a_reason_when_it_cannot_be():
    rec = NewsPrices(None, lambda: Book({"INFY": RISE_AFTER, "TCS": {-1800: 900.0}}))
    night = item("cnbc:night", recorded=to_epoch(datetime(2026, 12, 23, 20, 0)))
    backlog, plain = item("cnbc:old", backlog=True), item("cnbc:plain", symbols=())
    sample = item("sample:1", source="sample")
    off, stale = item("cnbc:off", symbols=("ZZZ",)), item("cnbc:stale", symbols=("TCS",))
    done = rec.check([night, backlog, plain, sample, off, stale], DUE)
    assert set(done) == {"cnbc:night", "cnbc:off", "cnbc:stale"}
    assert rec.checks[("cnbc:night", "INFY")].status == CLOSED  # known at once: no need to wait
    assert rec.checks[("cnbc:off", "ZZZ")].status == OFF_FEED
    assert rec.for_item(backlog, DUE) == [] and rec.for_item(plain, DUE) == [] and rec.for_item(sample, DUE) == []
    late = item("cnbc:late")  # in market hours, but the app looks only after the price record has moved on
    assert rec.check([late], T0 + LATE_SEC + 1) == [] and rec.for_item(late, T0 + LATE_SEC + 1)[0]["status"] == MISSED


@pytest.mark.unit
def test_a_stale_price_is_no_price_not_a_flat_move():
    rec = NewsPrices(None, lambda: Book({"TCS": {-1800: 900.0}}))
    rec.check([item(symbols=("TCS",))], DUE)
    assert rec.checks[("cnbc:1", "TCS")].status == OK  # the fake book has no staleness rule: PriceBook.at does

    class Stale(Book):
        def at(self, symbol: str, ts: int) -> float | None:
            return None if ts > T0 else super().at(symbol, ts)

    rec = NewsPrices(None, lambda: Stale({"TCS": RISE_AFTER}))
    rec.check([item(symbols=("TCS",))], DUE)
    assert rec.checks[("cnbc:1", "TCS")].status == NO_PRICE


@pytest.mark.unit
def test_nothing_is_checked_without_a_price_book_until_it_is_too_late():
    rec = NewsPrices(None, lambda: None)
    it = item()
    assert rec.check([it], DUE) == [] and rec.for_item(it, DUE)[0]["status"] == MISSED
    assert rec.check([item("cnbc:n", recorded=to_epoch(datetime(2026, 12, 23, 20, 0)))], DUE) == ["cnbc:n"]


@pytest.mark.unit
def test_checks_are_kept_for_a_week_on_disk_and_read_back(tmp_path):
    rec = NewsPrices(tmp_path, lambda: Book({"INFY": RISE_AFTER}))
    rec.load(DUE)
    rec.check([item()], DUE)
    again = NewsPrices(tmp_path, lambda: None)
    again.load(DUE)
    assert again.checks == rec.checks
    old = tmp_path / "2026-12-01.jsonl"
    old.write_text((tmp_path / "2026-12-23.jsonl").read_text())
    pruned = NewsPrices(tmp_path, lambda: None)
    pruned.load(DUE)
    assert not old.exists() and len(pruned.checks) == 1


@pytest.mark.unit
def test_saved_checks_are_read_back_by_days_in_arrival_order_each_stock_once(tmp_path):
    """What the Events tab's export reads (0.26.1): the day files, not the checks in memory."""
    def lines(*checks: PriceCheck) -> str:
        return "".join(json.dumps(asdict(c)) + "\n" for c in checks)

    later = PriceCheck("cnbc:2", "cnbc", "INFY", T0 + 60, CLOSED)
    first = PriceCheck("cnbc:1", "cnbc", "TCS", T0, CLOSED)
    again = PriceCheck("cnbc:1", "cnbc", "TCS", T0, NO_PRICE)  # the same stock written again: the later line counts
    too_old = PriceCheck("cnbc:0", "cnbc", "SBIN", T0 - 3 * 86400, CLOSED)  # its item came before the 3 days
    (tmp_path / "2026-12-21.jsonl").write_text(lines(too_old))
    (tmp_path / "2026-12-23.jsonl").write_text(lines(later, first) + "not json\n" + lines(again))
    (tmp_path / "2026-12-20.jsonl").write_text(lines(PriceCheck("cnbc:9", "cnbc", "ITC", T0 - 3 * 86400, OFF_FEED)))
    rec = NewsPrices(tmp_path, lambda: None)
    assert rec.saved(T0 + 3600, days=3) == [again, later]
    assert rec.checks == {}  # read from the files: nothing loaded into the engine's own record
    assert rec.saved(T0 + 3600, days=4)[0].symbol == "ITC" and NewsPrices(None, lambda: None).saved(T0) == []
    (tmp_path / "2026-12-22.jsonl").mkdir()  # a day that cannot be read is skipped, the rest still come back
    assert rec.saved(T0 + 3600, days=3) == [again, later]


@pytest.mark.unit
def test_a_saved_line_is_never_trusted():
    good = PriceCheck("k", "cnbc", "INFY", T0, OK, (1.0, 1.0, 1.0, 1.0, 1.0, 1.0), 10.0)
    assert _check_from('{"key": "k", "source": "cnbc", "symbol": "INFY", "t0": 1, "status": "ok", '
                       '"prices": [1, 1, 1, 1, 1, 1], "cost_bps": 10}') == PriceCheck(
        "k", "cnbc", "INFY", 1, OK, good.prices, 10.0)
    for bad in ("not json", "[]", '{"key": "k", "source": "nowhere", "symbol": "X", "t0": 1, "status": "ok"}',
                '{"key": "k", "source": "cnbc", "symbol": "X", "t0": 1, "status": "made up"}',
                '{"key": "k", "source": "cnbc", "symbol": "X", "t0": 1, "status": "ok", "prices": [1, 2]}',
                '{"key": "k", "source": "cnbc", "symbol": "X", "t0": 1, "status": "ok", "prices": [1,1,1,1,1,-1]}',
                '{"key": "k", "source": "cnbc", "symbol": "X", "t0": "soon", "status": "closed"}'):
        assert _check_from(bad) is None, bad


@pytest.mark.unit
def test_the_summary_counts_per_source_over_the_kept_days():
    rec = NewsPrices(None, lambda: Book({"INFY": RISE_AFTER, "TCS": RISE_BEFORE, "SBIN": FLAT}))
    rec.check([item("cnbc:1", ("INFY", "TCS")), item("mint:1", ("SBIN",), source="mint"),
               item("mint:2", ("SBIN",), recorded=to_epoch(datetime(2026, 12, 23, 20, 0)), source="mint")], DUE)
    s = rec.summary()
    assert s["cnbc"] == {"checked": 2, "moved": 2, "first": 1, "beat": 1, "closed": 0, "no_price": 0,
                         "median_left_net": s["cnbc"]["median_left_net"], "days": 1}
    assert s["mint"]["checked"] == 1 and s["mint"]["moved"] == 0 and s["mint"]["closed"] == 1


# ----- on the screens and in Telegram ------------------------------------------------------------------
@pytest.mark.unit
def test_the_desk_pushes_a_checked_row_in_place_and_each_source_carries_its_summary():
    book = NewsBook(None, started=T0 - 3600)
    clock = [float(T0)]
    rec = NewsPrices(None, lambda: Book({"INFY": RISE_AFTER}))
    desk = NewsDesk(book, [news.CNBC_TV18], "live", clock=lambda: clock[0], prices=rec)
    book.record([item()], T0, T0 - 600)
    first = desk.message()
    assert first["prices"] is True and first["items"][0]["price"] == [{"symbol": "INFY", "status": WAITING,
                                                                       "due": DUE}]
    assert desk.check_prices(T0 + 60) is None
    clock[0] = DUE
    msg = desk.check_prices(DUE)
    assert msg["refresh"] is True and msg["partial"] is True and [r["key"] for r in msg["items"]] == ["cnbc:1"]
    assert msg["items"][0]["price"][0]["first"] is True
    assert msg["sources"][0]["price"]["checked"] == 1 and msg["sources"][0]["price"]["first"] == 1


@pytest.mark.unit
def test_practice_news_and_rows_without_a_record_carry_no_price():
    desk = NewsDesk(NewsBook(None, started=0), [news.SAMPLE], "sample", clock=lambda: T0)
    msg = desk.message()
    assert msg["prices"] is False and all(s["price"] is None for s in msg["sources"])
    assert item_row(item(), set())["price"] == []


@pytest.mark.unit
def test_telegram_news_says_what_the_price_did_and_how_often_news_came_first():
    rec = NewsPrices(None, lambda: Book({"INFY": RISE_AFTER}))
    book = NewsBook(None, started=T0 - 3600)
    desk = NewsDesk(book, [news.CNBC_TV18], "live", clock=lambda: DUE, prices=rec)
    book.record([item()], T0, T0 - 600)
    desk.check_prices(DUE)
    text = news_text(desk.message())
    assert "price INFY +0.10% in the 2 min before, +0.90% in the 30 min after (came first)" in text
    assert "CNBC-TV18: 1 checked, 1 moved 0.2% or more, 1 came first, 1 left enough after costs" in text
    assert price_text({"symbol": "TCS", "status": "off feed"}) == "TCS: not on the price feed"


# ----- the three outlet feeds ------------------------------------------------------------------------------
def _rss(items: str) -> bytes:
    return (f'<?xml version="1.0" encoding="UTF-8"?><rss xmlns:media="http://search.yahoo.com/mrss/" '
            f'xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0"><channel><title>t</title>{items}'
            f"</channel></rss>").encode()


CNBC_ITEM = ("<item><title><![CDATA[Made-up: Infosys shares rise 2% after a deal win]]></title>"
             "<link><![CDATA[https://www.cnbctv18.com/market/made-up-1.htm]]></link><description><![CDATA[x]]>"
             "</description><pubDate><![CDATA[Thu, 24 Dec 2026 10:24:10 +0530]]></pubDate><dc:creator>A</dc:creator>"
             "<guid><![CDATA[https://www.cnbctv18.com/market/made-up-1.htm]]></guid></item>")
MINT_ITEM = ("<item><title><![CDATA[Made-up: Paytm shares fall on a payments decision]]></title>"
             "<link><![CDATA[https://www.livemint.com/market/made-up-2.html]]></link><description>d</description>"
             "<pubDate><![CDATA[Thu, 24 Dec 2026 10:12:52 +0530]]></pubDate></item>")
BL_ITEM = ("<item><title><![CDATA[Made-up: Reserve Bank of India holds rates; City Union Bank rises]]></title>"
           "<description>d</description><link><![CDATA[https://www.thehindubusinessline.com/markets/made-up-3/]]>"
           "</link><guid>article-1</guid><pubDate><![CDATA[Thu, 24 Dec 2026 10:15:27 +0530]]></pubDate></item>")


@pytest.mark.unit
@pytest.mark.parametrize("key, body, symbols, hhmmss", [
    ("cnbc", CNBC_ITEM, ("INFY",), (10, 24, 10)),
    ("mint", MINT_ITEM, ("PAYTM",), (10, 12, 52)),
    ("bl", BL_ITEM, ("CUB",), (10, 15, 27)),
])
def test_each_new_outlet_feed_reads_with_its_time_to_the_second_and_its_tags(key, body, symbols, hhmmss):
    (row,) = parse_rss(_rss(body), key)
    assert row.source == key and row.kind == news.HEADLINE and row.link.startswith("https://")
    assert row.published == to_epoch(datetime(2026, 12, 24, *hhmmss))
    assert find_symbols(row.title) == symbols


@pytest.mark.unit
def test_the_new_outlets_are_live_sources_and_on_by_default():
    assert {"cnbc", "mint", "bl"} <= {s.key for s in news.LIVE_SOURCES} and set(NEWS_SOURCES) == {
        s.key for s in news.LIVE_SOURCES}
    assert from_dict({}).news.sources == NEWS_SOURCES
    # a setting saved before 0.15 with every source on stays "every source"; a pick of some stays as picked
    assert from_dict({"news": {"sources": ["nse", "et", "bs", "gdelt"]}}).news.sources == NEWS_SOURCES
    assert from_dict({"news": {"sources": ["nse", "et"]}}).news.sources == ("nse", "et")


@pytest.mark.unit
@pytest.mark.parametrize("headline, symbols", [
    ("Reserve Bank of India keeps the repo rate unchanged", ()),
    ("State Bank of India and Bank of India raise deposit rates", ("BANKINDIA", "SBIN")),
    ("Union Bank of India and City Union Bank report", ("CUB", "UNIONBANK")),
    ("South Indian Bank falls while Indian Bank rises", ("INDIANB",)),
    ("SBI Securities picks two stocks; SBI Life and SBI Card fall", ("SBICARD", "SBILIFE")),
    ("M&M Financial disbursements grow; M&M sales up", ("M&M",)),
    ("LTM revenue grows at LTIMindtree peers", ("LTM",)),
    ("Zomato parent Eternal and Swiggy shares jump", ("ETERNAL", "SWIGGY")),
])
def test_the_f_and_o_name_table_tags_what_a_headline_names_and_nothing_inside_another_name(headline, symbols):
    assert find_symbols(headline) == symbols


@pytest.mark.unit
def test_the_live_desk_gets_the_price_record_and_practice_news_does_not(tmp_path):
    from obscan.controller import Controller
    from obscan.settings import SettingsStore

    store = SettingsStore(tmp_path / "settings.json")
    store.save(from_dict({"news": {"enabled": True, "sources": ["cnbc"]}}))
    phone = Controller(store=store, news_mode="settings")
    desk = phone._news_desk(store.load())
    assert desk.prices is phone._news_prices and desk.prices.folder == tmp_path / "newsprice"
    assert phone._price_book() is None  # no feed yet: nothing to check against, so nothing is marked off the feed
    assert phone._trade_value() == store.load().notify.trade_value
    practice = Controller(news_mode="sample")
    assert practice._news_desk(Settings()).prices is None
