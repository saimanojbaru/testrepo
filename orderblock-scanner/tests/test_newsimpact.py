"""The Events tab's impact links: which sectors and stocks an item may move, which way, and why."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import pytest

from obscan import news
from obscan.drivers import PriceBook
from obscan.indices import BY_SYMBOL
from obscan.models import Tick
from obscan.news import FILING, HEADLINE, NewsItem, find_symbols
from obscan.newsdesk import NewsBook, NewsDesk, item_row, news_text, read_interval, sample_items
from obscan.newsimpact import (
    SECTOR_LABEL,
    event_kind,
    impact_of,
    impact_text,
    link_text,
    session_of,
)
from obscan.newsthemes import THEMES
from obscan.newstrack import NewsTracker
from obscan.sectors import OTHER, SECTOR_MEMBERS, sector_of
from obscan.settings import NEWS_SOURCES, NEWS_SOURCES_0_15, from_dict
from obscan.stocknames import FNO_NAMES
from obscan.timeutil import IST


def ist(y: int, mo: int, d: int, h: int, mi: int, s: int = 0) -> int:
    return int(datetime(y, mo, d, h, mi, s, tzinfo=IST).timestamp())


def headline(title: str, source: str = "et") -> NewsItem:
    return NewsItem("k:" + title, source, HEADLINE, title, "", "", ist(2026, 12, 24, 10, 0),
                    symbols=find_symbols(title), recorded=ist(2026, 12, 24, 10, 0, 20))


def links(title: str) -> dict[str, tuple[int, int, tuple[str, ...]]]:
    """label -> (effect, move, symbols)"""
    return {x.label: (x.effect, x.move, x.symbols) for x in impact_of(headline(title)).links}


# ----- the theme table --------------------------------------------------------------------------------------
def test_every_theme_names_only_fno_stocks_or_indices_and_says_why():
    keys = [t.key for t in THEMES]
    assert len(keys) == len(set(keys)) and len(THEMES) >= 35
    for theme in THEMES:
        assert theme.exposures and theme.label and theme.rises
        for e in theme.exposures:
            assert e.symbols and e.when_up in (-1, 0, 1) and len(e.why) > 20, (theme.key, e.label)
            bad = [s for s in e.symbols if s not in FNO_NAMES and s not in BY_SYMBOL]
            assert not bad, (theme.key, e.label, bad)


def test_every_fno_stock_has_a_sector_and_sits_in_one_group_only():
    assert [s for s in FNO_NAMES if sector_of(s) == OTHER] == []
    members = [s for group in SECTOR_MEMBERS.values() for s in group]
    assert len(members) == len(set(members))
    assert set(SECTOR_MEMBERS) <= set(SECTOR_LABEL)


# ----- which way a theme moved ---------------------------------------------------------------------------
def test_falling_crude_helps_fuel_retailers_and_hurts_producers():
    got = links("Crude oil falls 3% as OPEC+ agrees to raise output")
    assert got["Fuel retailers"][:2] == (1, -1) and got["Oil producers"][:2] == (-1, -1)
    assert got["Refiner"][0] == 0  # reliance: either way
    assert links("Brent tops $90 on supply worries")["Fuel retailers"][0] == -1


def test_a_quantity_is_not_a_price_and_not_is_not_a_move():
    assert links("India's November crude oil imports fall to lowest since August")["Fuel retailers"][1] == 0
    assert links("Property prices may not rise at past pace in 2027")["Real estate"][1] == 0


def test_rbi_rate_cuts_help_lenders_and_leave_banks_mixed():
    got = links("RBI cuts repo rate by 25 bps to 5.25%")
    assert got["NBFCs and housing lenders"][0] == 1 and got["Real estate"][0] == 1 and got["Banks"][0] == 0
    assert links("RBI hikes repo rate by 25 bps")["NBFCs and housing lenders"][0] == -1
    assert "NBFCs and housing lenders" not in links("ECB cuts interest rates for the third time")
    assert links("RBI likely to hold rates steady, says SBI Research")["Real estate"][1] == 0


def test_the_fed_moves_the_whole_market_and_fed_up_is_not_the_fed():
    assert links("Fed cuts rates by 25 bps, signals more easing")["Whole market"][0] == 1
    assert links("Powell says Fed may hike again")["Whole market"][0] == -1
    assert links("Traders fed up with slow markets") == {}


def test_a_weaker_rupee_helps_it_exporters_and_hurts_fuel_retailers():
    got = links("Rupee falls 28 paise to 92.41 against US dollar in early trade")
    assert got["IT services"][0] == 1 and got["Pharma exporters"][0] == 1 and got["Fuel retailers"][0] == -1


def test_trade_deals_and_tariff_hikes_point_opposite_ways_and_telecom_tariffs_are_their_own():
    assert links("US hikes tariffs on Indian auto parts to 25%")["Auto-part exporters"][0] == -1
    assert links("India and US sign trade deal, tariffs cut to 15%")["Auto-part exporters"][0] == 1
    telecom = links("Jio, Airtel hike mobile tariffs by 15%")
    assert telecom["Telecom"][0] == 1 and "Auto-part exporters" not in telecom


def test_war_and_ceasefire_and_a_price_war():
    assert links("Israel-Iran war escalates after missile strikes")["Defence makers"][0] == 1
    assert links("Ceasefire between Israel and Iran holds")["Defence makers"][0] == -1
    assert links("Quick commerce price war heats up") == {} or "Defence makers" not in links(
        "Quick commerce price war heats up")


def test_gold_and_crude_listing_posts_and_edible_oil_are_not_misread():
    assert "Gold-loan lenders" not in links("Gold Rate Today in Delhi: check 24K price")
    assert "Fuel retailers" not in links("Palm oil prices rise as Indonesia curbs exports")
    assert links("Edible oil prices rise as Indonesia curbs exports")["Food and soap makers"][0] == -1
    assert links("Gold, silver pare gains, slip up to 0.5%")["Gold-loan lenders"][0] == -1


def test_foreign_inflation_is_not_india_inflation():
    assert links("Japan’s inflation picks up ahead of BOJ") == {}
    assert links("India's retail inflation rises to 6.2% in November")["FMCG"][0] == -1


# ----- named stocks, customers and peers ----------------------------------------------------------------
def test_a_company_name_is_not_a_theme():
    got = links("Hindustan Zinc Q3 profit jumps 20%")
    assert got["Named"][0] == 1 and "Zinc and silver miners" not in got
    assert "Fuel retailers" not in links("Oil India shares rise after results")
    assert "Aluminium makers" not in links("Vedanta Aluminium approves ₹3,400 crore share buyback")


def test_an_order_win_is_good_for_the_winner_and_says_nothing_of_the_customer():
    got = impact_of(headline("NBCC India bags ₹207 crore orders from HAL, HUDCO")).links
    assert [(x.label, x.symbols, x.effect) for x in got if x.kind == "named"] == [
        ("Named", ("NBCC",), 1), ("Named as the customer", ("HAL",), 0)]
    only_customer = impact_of(headline("Ion Exchange India bags ₹199 crore order from Adani Power")).links
    assert [x.kind for x in only_customer] == ["named"] and only_customer[0].effect == 0


def test_results_read_across_to_peers_in_like_for_like_sectors_only():
    tcs = links("TCS Q3 net profit rises 8% to ₹12,400 crore")
    assert tcs["Named"][0] == 1 and tcs["Same sector as TCS"][0] == 1 and "INFY" in tcs["Same sector as TCS"][2]
    assert "Same sector as HINDZINC" not in links("Hindustan Zinc Q3 profit jumps 20%")  # metals move apart
    assert links("Tata Consumer Q4 net profit falls 19%")["Named"][0] == -1


def test_fda_news_about_one_company_stays_with_that_company():
    got = links("Sun Pharma gets USFDA approval for generic drug")
    assert got["Named"][0] == 1 and "Pharma exporters" not in got
    assert links("USFDA issues warning letter to Granules unit")["Pharma exporters"][0] == -1


def test_a_filing_is_read_by_its_subject_not_the_company_name():
    item = NewsItem("nse:1", "nse", FILING, "Oil and Natural Gas Corporation Limited",
                    "Bagging/Receiving of orders/contracts", "", 0, symbols=("ONGC",))
    got = impact_of(item)
    assert got.links[0].symbols == ("ONGC",) and got.links[0].effect == 1 and not got.themes


def test_an_item_with_no_link_has_no_sectors():
    got = impact_of(headline("Five things to know before you buy a car"))
    assert got.links == () and got.sectors == () and impact_text(got.row()) == ""


# ----- when it came and how the stocks are moving -------------------------------------------------------
@pytest.mark.parametrize("hm, want", [((7, 0), "pre_open"), ((9, 14), "pre_open"), ((9, 15), "market"),
                                      ((15, 29), "market"), ((15, 30), "after_close"), ((22, 59), "after_close"),
                                      ((23, 0), "overnight"), ((6, 59), "overnight")])
def test_session_of_follows_the_indian_clock(hm, want):
    assert session_of(ist(2026, 12, 24, *hm)) == want
    assert session_of(ist(2026, 12, 26, *hm)) == "weekend" and session_of(None) is None


def quotes() -> NewsTracker:
    """A tracker on a price record: BPCL 100.5 and IOC 99 in the ten minutes before 10:00, then BPCL 101 and IOC 99;
    both closed the day before at 100."""
    book = PriceBook()
    for h, minutes, bpcl in ((9, range(50, 60), 100.5), (10, range(0, 5), 101.0)):
        for m in minutes:
            book.on_tick(Tick("BPCL", ist(2026, 12, 24, h, m, 30), bpcl, prev_close=100.0))
            book.on_tick(Tick("IOC", ist(2026, 12, 24, h, m, 30), 99.0, prev_close=100.0))
    return NewsTracker(lambda: book)


# ----- rows, Telegram, sources ----------------------------------------------------------------------------
def test_a_row_carries_impact_session_moves_and_the_watchlist_stocks_it_reaches():
    item = headline("Crude oil falls 3% as OPEC+ agrees to raise output")
    row = item_row(item, {"BPCL", "TCS"}, now=ist(2026, 12, 24, 10, 5), tracker=quotes())
    assert row["session"] == "market" and row["group"] == "markets" and row["linked_mine"] == ["BPCL"]
    assert not row["mine"] and row["impact"]["sectors"][0] == {"key": "OIL & GAS", "label": "Oil and gas"}
    assert set(row["moves"]) == {"BPCL", "IOC"} and row["moves"]["BPCL"] == {"symbol": "BPCL", "since": 49.8,
                                                                            "day": 100.0}
    assert row["moves"]["IOC"]["since"] == 0.0 and row["track"]["t0"] == ist(2026, 12, 24, 10, 0)
    assert link_text(row["impact"]["links"][0]) == "Fuel retailers likely helped (BPCL IOC HINDPETRO)"
    text = news_text({"mode": "live", "items": [row]}, "IOC")
    assert "may move: Sectors: Oil and gas" in text and "textbook links, not tested" in text
    assert "(market hours)" in text


def test_without_a_price_feed_a_row_has_no_moves():
    desk = NewsDesk(NewsBook(None, started=0), [news.ET_MARKETS], "live", clock=lambda: ist(2026, 12, 24, 10, 0),
                    tracker=NewsTracker(lambda: None))
    row = desk.update([headline("Rupee falls 28 paise")])["items"][0]
    assert row["moves"] == {} and row["track"]["stocks"] == [] and row["track"]["feed"] == "none"


def test_new_sources_read_iso_dates_and_keep_only_what_moves_markets():
    assert news.feed_time("2026-12-24T09:58:15+05:30") == ist(2026, 12, 24, 9, 58, 15)
    assert news.feed_time("Thu, 24 Dec 2026 09:58:15 +0530") == ist(2026, 12, 24, 9, 58, 15)
    assert news.feed_time("not a date") is None and news.feed_time("2026-13-40") is None
    assert news.FED.wanted("Federal Reserve issues FOMC statement")
    assert not news.FED.wanted("Federal Reserve Board issues enforcement action with former employee of a bank")
    assert not news.FED.wanted("Federal Reserve announces revised tentative schedule of FOMC meetings in 2027")
    assert news.RBI.wanted("RBI imposes monetary penalty on Kotak Mahindra Bank")
    assert not news.RBI.wanted("Money Market Operations as on December 23, 2026")
    assert not news.NDTV_PROFIT.wanted("Gold Rate Today In Delhi: Check 24K, 22K Prices")
    feed = (b'<rss><channel><item><title>Federal Reserve issues FOMC statement</title><link>https://x.test/a</link>'
            b'<pubDate>Wed, 09 Dec 2026 14:00:00 -0500</pubDate></item><item><title>Federal Reserve Board announces'
            b' pricing</title><link>https://x.test/b</link></item></channel></rss>')
    assert [i.title for i in news.parse_rss(feed, "fed")] == ["Federal Reserve issues FOMC statement"]


def test_news_from_abroad_is_read_at_full_pace_overnight_and_indian_news_slows():
    night = ist(2026, 12, 24, 1, 0)
    assert read_interval(news.FED, night) == news.FED.poll_sec
    assert read_interval(news.ET_ECONOMY, night) == news.ET_ECONOMY.poll_sec * 5
    groups = {s.group for s in news.LIVE_SOURCES}
    assert groups == set(news.SOURCE_GROUPS) and news.NSE.group == "filings"


def test_a_saved_full_set_of_sources_grows_with_the_new_sources():
    assert from_dict({"news": {"sources": list(NEWS_SOURCES_0_15)}}).news.sources == NEWS_SOURCES
    assert from_dict({"news": {"sources": ["nse", "rbi"]}}).news.sources == ("nse", "rbi")


def test_a_row_says_when_it_came_and_which_watched_stocks_it_names_or_reaches():
    row = item_row(headline("Crude oil falls 3% as OPEC+ agrees to raise output"), {"BPCL", "TCS"},
                   now=ist(2026, 12, 24, 10, 5))
    assert row["session_label"] == "Market hours" and row["watched"] == ["BPCL"]
    night = NewsItem("n", "bbc", HEADLINE, "Crude oil jumps 4% after the attack", "", "", ist(2026, 12, 24, 1, 10),
                     recorded=ist(2026, 12, 24, 1, 10, 30))
    assert item_row(night, set())["session_label"] == "Overnight"


def test_the_same_story_from_two_sources_is_one_line_from_the_first_and_filings_stay_apart():
    def row(key: str, source: str, title: str, recorded: int, kind: str = HEADLINE) -> dict:
        return {"key": key, "source": source, "source_name": source, "kind": kind, "title": title, "text": "",
                "symbols": [], "published": recorded - 30, "recorded": recorded, "gap": 30, "backlog": False,
                "impact": {}, "session": "market"}

    rows = [row("b", "bs_eco", "RBI cuts repo rate by 25 bps", 1200),
            row("a", "et_eco", "RBI cuts repo rate by 25 bps!", 1100),
            row("f1", "nse", "HDFC Bank Limited", 1000, FILING), row("f2", "nse", "HDFC Bank Limited", 900, FILING)]
    text = news_text({"mode": "live", "items": rows})
    assert text.count("RBI cuts repo rate") == 1 and "et_eco" in text and "bs_eco" not in text
    assert text.count("HDFC Bank Limited") == 2


def test_every_source_says_its_group_and_every_live_source_has_a_box_in_settings():
    desk = NewsDesk(NewsBook(None, started=0), [news.NSE, news.FED], "live", clock=lambda: 0)
    assert [(s["group"], s["group_name"]) for s in desk.sources(0)] == [
        ("filings", "Exchange filings"), ("world", "World")]
    html = (Path(__file__).resolve().parents[1] / "obscan" / "web" / "index.html").read_text(encoding="utf-8")
    boxes = html[html.index('id="newsSources"'):html.index("</fieldset>", html.index('id="newsSources"'))]
    assert re.findall(r'type="checkbox" value="(\w+)"', boxes) == list(NEWS_SOURCES)


def test_practice_news_shows_what_an_item_may_move_from_the_first_read():
    rows = [item_row(i, set()) for i in sample_items(1, ist(2026, 12, 24, 10, 0))]
    assert all(r["title"].startswith("Practice sample") for r in rows)
    crude = next(r for r in rows if "crude" in r["title"])
    assert crude["title"].endswith("(made-up example)")
    assert [link["label"] for link in crude["impact"]["links"]][:2] == ["Fuel retailers", "Oil producers"]


def test_event_kind_reads_results_and_order_wins_from_the_subject_or_headline():
    def filing(subject: str) -> NewsItem:
        return NewsItem("k", "nse", FILING, "Some Company Limited", subject, "", 1)

    results = ["Financial Result Updates", "Integrated Filing- Financial", "Publish Audited Results"]
    orders = ["Bagging/Receiving of orders/contracts", "Bagging/Receiving of orders/contracts (Sub-para 4-Para B)"]
    neither = ["Clarification - Financial Results", "Reply to Clarification- Financial results",
               "Board Meeting Intimation for Financial Results", "Newspaper Publication - Financial Results",
               "Outcome of Board Meeting", "Action(s) taken or orders passed",
               "Receipt of order from GST authority"]  # a tax or court order is not a win
    assert [event_kind(filing(x)) for x in results] == ["results"] * 3
    assert [event_kind(filing(x)) for x in orders] == ["order"] * 2
    assert {event_kind(filing(x)) for x in neither} == {"other"}
    assert event_kind(headline("NBCC India bags \u20b9207 crore orders from HAL, HUDCO")) == "order"
    assert event_kind(headline("Court orders probe into the firm")) == "other"
