"""The News tab: each item's source time, recorded time and gap; parsing untrusted feeds; the record that keeps
an item's first time across restarts; the reading clock; and the guard that news feeds no alert."""

import asyncio
import gzip
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from obscan import news, newsdesk
from obscan.config import ScannerConfig
from obscan.controller import Controller
from obscan.news import (
    FILING,
    NewsError,
    NewsItem,
    find_symbols,
    gap_text,
    hms,
    nse_time,
    parse_gdelt,
    parse_nse,
    parse_rss,
    rfc822_time,
)
from obscan.newsdesk import NewsBook, NewsDesk, SourceState, news_text, pause_limit, read_interval
from obscan.settings import NEWS_SOURCES, Settings, SettingsStore, apply_update, from_dict, public_view
from tests.test_controller import sim_factory
from tests.test_flow import _imports

IST = timezone(timedelta(hours=5, minutes=30))


def ist(*args: int) -> int:
    return int(datetime(*args, tzinfo=IST).timestamp())


# The shapes NSE's announcements RSS sends (Indian time, no zone), an XBRL item listed before its PDF.
NSE_FEED = b"""<rss version="2.0"><channel><title>NSE News - Latest Announcements</title>
<item><title>Smartlink Holdings Limited</title>
<link>https://nsearchives.nseindia.in/corporate/xbrl/AIATOP_1977_WebXMLFile_20261224_014300534.xml</link>
<description>SMARTLINK HOLDINGS LIMITED has informed the Exchange |SUBJECT: Actions initiated-XBRL</description>
<pubDate>24-Dec-2026 01:43:03</pubDate></item>
<item><title>Smartlink Holdings Limited</title>
<link>https://nsearchives.nseindia.in/corporate/SMARTLINK_24122026011820_Intimation_GST_order.pdf</link>
<description>Smartlink Holdings Limited has informed the Exchange |SUBJECT: Action(s) initiated or orders passed
</description>
<pubDate>24-Dec-2026 01:18:45</pubDate></item>
<item><title>Bajaj Electricals Limited</title>
<link>https://nsearchives.nseindia.in/corporate/BAJAJELEC_24122026002819_SignedSEIntimation.pdf</link>
<description>Bajaj Electricals Limited has informed the Exchange |SUBJECT: Action(s) taken or orders passed
</description>
<pubDate>24-Dec-2026 00:33:06</pubDate></item>
</channel></rss>"""

OUTLET_FEED = b"""<rss version="2.0"><channel><title>ET Markets</title>
<item><title>Sensex, Nifty end higher; HDFC Bank &amp; Infosys lead</title>
<link>https://economictimes.indiatimes.com/markets/stocks/news/sensex-nifty-end-higher/articleshow/1.cms</link>
<pubDate>Thu, 24 Dec 2026 02:36:28 +0530</pubDate></item>
<item><title><![CDATA[<b>Vedanta Aluminium</b> announces a buyback]]></title>
<link>javascript:alert(1)</link><pubDate>Wed, 23 Dec 2026 21:52:09 +0530</pubDate></item>
<item><title>A story with no zone on its date</title>
<link>https://economictimes.indiatimes.com/markets/a/2.cms</link><pubDate>Wed, 23 Dec 2026 20:00:00</pubDate></item>
</channel></rss>"""

GDELT_REPLY = json.dumps({"articles": [
    {"url": "https://economictimes.indiatimes.com/markets/stocks/news/sensex-nifty-end-higher/articleshow/1.cms",
     "title": "Sensex, Nifty end higher", "seendate": "20261223T211500Z", "domain": "economictimes.indiatimes.com"},
    {"url": "https://www.livemint.com/market/bank-nifty-slips-11.html", "title": "Bank Nifty slips as lenders fall",
     "seendate": "20261223T213000Z", "domain": "livemint.com"},
]}).encode()


# ----- times ------------------------------------------------------------------------------------------
def test_each_source_time_is_read_to_the_second_in_its_own_zone():
    assert nse_time("24-Dec-2026 01:18:45") == ist(2026, 12, 24, 1, 18, 45)  # NSE writes Indian time, no zone
    assert nse_time("24-Foo-2026 01:18:45") is None and nse_time("") is None
    assert rfc822_time("Thu, 24 Dec 2026 02:36:28 +0530") == ist(2026, 12, 24, 2, 36, 28)
    assert rfc822_time("Wed, 23 Dec 2026 20:00:00") == ist(2026, 12, 23, 20, 0, 0)  # no zone: Indian time
    assert news.gdelt_time("20261223T211500Z") == int(datetime(2026, 12, 23, 21, 15, tzinfo=timezone.utc).timestamp())
    assert hms(ist(2026, 12, 24, 1, 18, 45)) == "01:18:45"
    assert [gap_text(g) for g in (14, 271, 7500, -3, None)] == ["14 s", "4 m 31 s", "2 h 05 m", "-3 s", "no time"]


def test_nse_filings_carry_nse_time_the_symbol_and_the_filing_stamp_from_the_file_name():
    items = parse_nse(NSE_FEED)
    assert [i.kind for i in items] == [FILING] * 3
    xbrl, pdf, bajaj = items
    assert pdf.title == "Smartlink Holdings Limited" and pdf.text == "Action(s) initiated or orders passed"
    assert pdf.published == ist(2026, 12, 24, 1, 18, 45) and pdf.filed == ist(2026, 12, 24, 1, 18, 20)
    assert pdf.symbols == ("SMARTLINK",) and bajaj.symbols == ("BAJAJELEC",)
    assert xbrl.symbols == () and xbrl.filed == ist(2026, 12, 24, 1, 43, 0)  # the XBRL name has a stamp, no symbol
    book = NewsBook(None, started=ist(2026, 12, 24, 1, 0, 0))
    recorded = {i.key: i for i in book.record(items, ist(2026, 12, 24, 1, 43, 17), reading_since=book.started)}
    assert recorded[xbrl.key].symbols == ("SMARTLINK",)  # learnt from the same company's PDF in the same read
    assert recorded[xbrl.key].gap == 14 and not recorded[xbrl.key].backlog
    assert recorded[bajaj.key].backlog  # out before the app began reading: its gap is downtime, not lag


def test_outlet_feeds_keep_the_outlets_time_and_drop_markup_and_unsafe_links():
    items = parse_rss(OUTLET_FEED, "et")
    assert [i.title for i in items] == ["Sensex, Nifty end higher; HDFC Bank & Infosys lead",
                                        "A story with no zone on its date"]  # the javascript: link is dropped
    assert items[0].published == ist(2026, 12, 24, 2, 36, 28) and items[0].source == "et"
    assert news.clean("<b>Vedanta</b>  &amp; more", 50) == "Vedanta & more"
    assert news.clean("x" * 300, 10) == "x" * 9 + "…"


def test_gdelt_gives_the_time_it_saw_a_story_and_its_plain_text_limit_is_an_error():
    rows = parse_gdelt(GDELT_REPLY)
    assert [r.text for r in rows] == ["economictimes.indiatimes.com", "livemint.com"]
    assert rows[0].published == int(datetime(2026, 12, 23, 21, 15, tzinfo=timezone.utc).timestamp())
    # the same article from ET's feed and from GDELT is one item: the first source to list it keeps it
    assert rows[0].key == parse_rss(OUTLET_FEED, "et")[0].key
    with pytest.raises(NewsError, match="Please limit requests"):
        parse_gdelt(b"Please limit requests to one every 5 seconds.")
    assert parse_gdelt(b"{}") == [] and parse_gdelt(b"") == []
    assert "sourcecountry%3AIN" in news.gdelt_url() and "maxrecords=75" in news.gdelt_url()


def test_a_feed_that_declares_a_dtd_or_is_not_xml_is_refused():
    bomb = b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><rss>&b;</rss>'
    with pytest.raises(NewsError, match="DTD"):
        parse_rss(bomb, "et")
    for hidden in (bomb.replace(b'"1.0"?>', b'"1.0" encoding="utf-16"?>').decode().encode("utf-16"),
                   bomb.decode().encode("utf-16-be")):  # with and without a byte-order mark
        with pytest.raises(NewsError, match="two-byte encoding"):
            parse_rss(hidden, "et")
    with pytest.raises(NewsError, match="did not send a feed"):
        parse_nse(b"<html><body>Access Denied</body>")
    with pytest.raises(NewsError, match="more than a feed"):
        parse_rss(b"<rss>" + b" " * (news.MAX_FEED_BYTES + 1) + b"</rss>", "bs")


def test_headline_tags_name_watched_stocks_and_indices_but_not_their_lookalikes():
    assert find_symbols("Sensex, Nifty end higher; HDFC Bank & Infosys lead") == ("NIFTY", "SENSEX", "HDFCBANK", "INFY")
    assert find_symbols("Bank Nifty slips; Nifty Bank options heavy") == ("BANKNIFTY",)
    assert find_symbols("Nifty IT and Nifty 500 fall") == ()
    assert find_symbols("Vedanta Aluminium announces a buyback") == ()
    assert find_symbols("Vedanta shares rise") == ("VEDL",)
    assert find_symbols("SBI Life and SBI Card fall") == ("SBICARD", "SBILIFE")  # each its own F&O stock, not SBI
    assert find_symbols("SBI raises rates") == ("SBIN",)
    assert find_symbols("L&T wins an order; M&M up") == ("LT", "M&M")
    assert find_symbols("Irctc jumps", watch=("IRCTC",)) == ("IRCTC",)  # a watched stock the table lacks
    assert find_symbols("Zomato jumps") == ("ETERNAL",)  # the F&O table knows the old name
    assert find_symbols("Titanic Titan") == ("TITAN",)


# ----- the record -------------------------------------------------------------------------------------
def item(key: str, published: int | None, source: str = "et", title: str = "A headline") -> NewsItem:
    return NewsItem(key, source, "headline", title, "", f"https://example.in/{key}", published)


def test_gap_is_recorded_minus_source_time_and_backlog_stays_out_of_the_typical_gap():
    start = ist(2026, 12, 24, 9, 0, 0)
    book = NewsBook(None, started=start)
    book.record([item("old", start - 3600), item("a", start + 10)], start + 30, reading_since=start)
    book.record([item("b", start + 100), item("c", start + 150)], start + 160, reading_since=start)
    rows = {i.key: i for i in book.rows()}
    assert rows["old"].backlog and rows["old"].gap == 3630
    assert [rows[k].gap for k in ("a", "b", "c")] == [20, 60, 10] and not any(rows[k].backlog for k in "abc")
    assert book.stats(start + 200) == {"et": {"median_gap": 20, "gap_n": 3}}  # 3630 s of downtime left out
    assert [i.key for i in book.rows()] == ["b", "c", "a", "old"]  # newest arrival first, backlog by its own time
    no_time = book.record([item("t", None)], start + 300, reading_since=start)
    assert no_time[0].gap is None and not no_time[0].backlog
    assert book.record([item("u", None)], start + 400, reading_since=start + 400)[0].backlog  # first of a stretch


def test_an_item_keeps_its_first_recorded_time_across_reads_and_restarts(tmp_path):
    start = ist(2026, 12, 24, 9, 0, 0)
    book = NewsBook(tmp_path, started=start)
    book.loaded = True
    first = book.record([item("a", start + 5)], start + 20, reading_since=start)
    assert book.record([item("a", start + 5)], start + 80, reading_since=start) == []  # still listed: not new
    again = NewsBook(tmp_path, started=start + 3600)  # the app restarts an hour later
    again.load(start + 3600)
    assert again.rows()[0].recorded == first[0].recorded == start + 20  # never re-timed
    assert again.record([item("a", start + 5)], start + 3610, reading_since=start + 3610) == []
    late = again.record([item("z", start + 1800)], start + 3610, reading_since=start + 3610)
    assert late[0].gap == 1810 and late[0].backlog  # out while the app was off: downtime, not the source's lag
    assert (tmp_path / "2026-12-24.jsonl").read_text().count("\n") == 2


def test_old_day_files_are_pruned_and_damaged_lines_are_skipped(tmp_path):
    (tmp_path / "2026-12-01.jsonl").write_text("{}\n")
    (tmp_path / "notes.txt").write_text("kept")
    good = json.dumps({"key": "k", "source": "nse", "kind": "filing", "title": "T", "text": "", "link": "javascript:x",
                       "published": 1, "filed": None, "symbols": ["X"], "recorded": 5, "backlog": False})
    (tmp_path / "2026-12-24.jsonl").write_text("not json\n" + good + '\n{"source": "evil"}\n')
    book = NewsBook(tmp_path, started=0)
    book.load(ist(2026, 12, 24, 10, 0, 0))
    assert not (tmp_path / "2026-12-01.jsonl").exists() and (tmp_path / "notes.txt").exists()
    assert [i.key for i in book.rows()] == ["k"] and book.rows()[0].link == ""  # an unsafe saved link is dropped


# ----- reading -------------------------------------------------------------------------------------------
def test_sources_are_read_at_their_pace_and_five_times_slower_at_night():
    assert read_interval(news.NSE, ist(2026, 12, 24, 12, 0, 0)) == 30
    assert read_interval(news.NSE, ist(2026, 12, 24, 2, 0, 0)) == 150
    assert read_interval(news.SAMPLE, ist(2026, 12, 24, 2, 0, 0)) == 20
    assert read_interval(news.GDELT, ist(2026, 12, 24, 12, 0, 0)) == 300  # GDELT updates in 15-minute batches


def test_a_failed_read_backs_off_shows_its_error_and_the_next_good_read_clears_it():
    now = [float(ist(2026, 12, 24, 12, 0, 0))]
    replies: list[bytes | Exception] = [NewsError("nsearchives.nseindia.com refused the request (HTTP 403)"), NSE_FEED]

    def get(url: str, validators: dict | None = None) -> bytes:
        assert url == news.NSE_RSS
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    desk = NewsDesk(NewsBook(None, started=int(now[0])), [news.NSE], "live", get=get, clock=lambda: now[0])
    state = desk.states[0]
    msg = asyncio.run(desk.read(state))
    assert msg["sources"][0]["state"] == "error" and "HTTP 403" in msg["sources"][0]["error"]
    assert state.next_at == now[0] + 60  # 30 s doubled
    now[0] += 60
    msg = asyncio.run(desk.read(state))
    assert msg["sources"][0]["state"] == "ok" and msg["sources"][0]["error"] is None and len(msg["items"]) == 3
    assert msg["items"][1]["time_label"] == "NSE published" and msg["items"][1]["source_name"] == "NSE filings"


def test_fetch_reads_gzip_and_refuses_an_oversized_reply(monkeypatch):
    class Reply(io.BytesIO):
        def __init__(self, body: bytes, encoding: str = "") -> None:
            super().__init__(body)
            self.headers = {"Content-Encoding": encoding, "ETag": 'W/"2312-1798067014629"',
                            "Last-Modified": "Wed, 23 Dec 2026 23:03:34 GMT\r\nX-Evil: 1"}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    seen = {}

    def opener(body: bytes, encoding: str = ""):
        def urlopen(req, timeout):
            seen["ua"], seen["timeout"] = req.get_header("User-agent"), timeout
            return Reply(body, encoding)
        return urlopen

    monkeypatch.setattr(newsdesk.urllib.request, "urlopen", opener(gzip.compress(NSE_FEED), "gzip"))
    validators: dict[str, str] = {}
    assert newsdesk.fetch(news.NSE_RSS, validators) == NSE_FEED
    assert seen["ua"] == newsdesk.USER_AGENT and "obscan" not in seen["ua"] and seen["timeout"] == 20
    assert validators == {"etag": 'W/"2312-1798067014629"', "last_modified": ""}  # a header with a line break: dropped

    def unchanged(req, timeout):
        seen["if"] = req.get_header("If-none-match")
        raise newsdesk.urllib.error.HTTPError(req.full_url, 304, "Not Modified", {}, None)

    monkeypatch.setattr(newsdesk.urllib.request, "urlopen", unchanged)
    assert newsdesk.fetch(news.NSE_RSS, validators) is None and seen["if"] == 'W/"2312-1798067014629"'
    monkeypatch.setattr(newsdesk.urllib.request, "urlopen", opener(b"x" * (news.MAX_FEED_BYTES + 5)))
    with pytest.raises(NewsError, match="more than a feed"):
        newsdesk.fetch(news.NSE_RSS)


def test_the_recorded_time_is_when_the_reply_arrived_and_a_break_in_reading_starts_a_new_stretch():
    now = [float(ist(2026, 12, 24, 12, 0, 0))]
    start = int(now[0])
    replies = [NSE_FEED, NSE_FEED, NSE_FEED.replace(b"01:43:03", b"12:06:00")
               .replace(b"AIATOP_1977_WebXMLFile_20261224_014300534", b"AIATOP_1977_WebXMLFile_20261224_120600000")]

    def slow_get(url: str, validators: dict | None = None) -> bytes:
        now[0] += 3  # the reply takes three seconds to arrive
        return replies.pop(0)

    desk = NewsDesk(NewsBook(None, started=start), [news.NSE], "live", get=slow_get, clock=lambda: now[0])
    state = desk.states[0]
    first = asyncio.run(desk.read(state))
    assert state.reading_since == start + 3 and {r["recorded"] for r in first["items"]} == {start + 3}
    assert all(r["backlog"] for r in first["items"])  # all already out when reading began
    now[0] = start + 33
    asyncio.run(desk.read(state))
    assert state.reading_since == start + 3  # on time: the same stretch
    assert pause_limit(news.NSE, start) == 2 * 30 + 60
    now[0] = start + 600  # the phone lost its network for nine minutes
    late = asyncio.run(desk.read(state))
    assert state.reading_since == start + 603
    (row,) = late["items"]  # the filing listed at 12:06:00, while the app was not reading
    assert row["published"] == start + 360 and row["gap"] == 243 and row["backlog"]
    assert late["sources"][0]["reading_since"] == start + 603
    replies.append(None)  # the feed answers 304: nothing changed
    now[0] = start + 640
    same = asyncio.run(desk.read(state))
    assert same["items"] == [] and same["sources"][0]["state"] == "ok" and same["sources"][0]["listed"] == 3


def test_practice_samples_are_labelled_made_up_and_need_no_network():
    async def body():
        def no_network(url: str, validators: dict | None = None) -> bytes:
            raise AssertionError("practice news must not read the network")

        controller = Controller(feed_factory=sim_factory, cfg=ScannerConfig(), alert_score=50, news_mode="sample")
        await controller.start()
        controller.news.get = no_network
        msg = await asyncio.wait_for(_first_items(controller), 30)
        await controller.stop()
        return msg

    msg = asyncio.run(body())
    assert msg["mode"] == "sample" and len(msg["items"]) == 3
    assert all(r["title"].startswith("Practice sample") and r["link"] == "" for r in msg["items"])
    assert all(r["backlog"] for r in msg["items"])  # out "before" practice started
    later = newsdesk.sample_items(2, 1000, reading_since=990)
    assert later[0].published >= 990 and later[0].title.startswith("Practice sample")


async def _first_items(controller: Controller) -> dict:
    while True:
        msg = await controller.dispatch("GET", "/api/news")
        if msg["items"]:
            return msg
        await asyncio.sleep(0.05)


def test_news_is_off_unless_asked_for_and_follows_settings_on_the_phone(tmp_path):
    async def body():
        quiet = Controller()
        await quiet.start()
        off = await quiet.dispatch("GET", "/api/news")
        await quiet.stop()
        store = SettingsStore(tmp_path / "settings.json")
        store.save(from_dict({"news": {"enabled": True, "sources": ["nse", "gdelt"]}}))
        phone = Controller(store=store, news_mode="settings")
        desk = phone._news_desk(store.load())
        store.save(from_dict({"news": {"enabled": False}}))
        return off, desk, phone._news_desk(store.load())

    off, desk, disabled = asyncio.run(body())
    assert off["mode"] == "off" and off["items"] == []
    assert [s.spec.key for s in desk.states] == ["nse", "gdelt"] and desk.book.folder == tmp_path / "news"
    assert disabled is None
    with pytest.raises(ValueError, match="news mode"):
        Controller(news_mode="loud")


def test_settings_news_section_round_trips_and_refuses_an_unknown_source():
    s = apply_update(Settings(), {"news": {"enabled": "no", "sources": "NSE, bs, nse"}})
    assert s.news.enabled is False and s.news.sources == ("nse", "bs")
    assert public_view(s, 0)["news"] == {"enabled": False, "sources": ["nse", "bs"]}
    assert Settings().news.sources == NEWS_SOURCES == tuple(spec.key for spec in news.LIVE_SOURCES)
    with pytest.raises(ValueError, match="news sources"):
        from_dict({"news": {"sources": ["twitter"]}})


def test_telegram_news_lists_each_items_times_and_gap():
    start = ist(2026, 12, 24, 9, 0, 0)
    desk = NewsDesk(NewsBook(None, started=start), [news.NSE], "live", clock=lambda: start + 400)
    desk.book.record(parse_nse(NSE_FEED), start + 400, reading_since=start)
    text = news_text(desk.message())
    assert "01:43:03 NSE filings [SMARTLINK] - Smartlink Holdings Limited: Actions initiated-XBRL" in text
    assert "got 09:06:40" in text and "already out when the app began reading" in text
    assert "It changes no alert, grade or plan." in text
    assert news_text(desk.message(), "BAJAJELEC").count("Bajaj Electricals") == 1
    assert news_text({"mode": "off"}).startswith("News is off")


def test_rows_tag_index_weights_and_whether_a_stock_is_on_the_watchlist():
    book = NewsBook(None, started=0)
    desk = NewsDesk(book, [news.ET_MARKETS], "live", clock=lambda: 1000, watch=lambda: ("HDFCBANK",))
    book.record(parse_rss(OUTLET_FEED, "et"), 1000, reading_since=0)
    row = next(r for r in desk.message()["items"] if "HDFCBANK" in r["symbols"])
    assert row["mine"] is True and row["weights"][0]["symbol"] == "HDFCBANK" and row["weights"][0]["pct"] > 2


# ----- display only ----------------------------------------------------------------------------------
NEWS_MODULES = {"news", "newsdesk", "newsexport", "newsprice", "newsimpact", "newstrack", "newsthemes",
                "stocknames"}
ALERT_ROOTS = ("engine", "insights", "priority", "journal", "protocol", "options", "optwatch", "evaluate",
               "calibrate", "evidence", "quality", "costs", "runtime", "board", "review", "profiles", "factors")


def test_nothing_on_the_alert_grade_plan_or_forward_test_path_imports_the_news_even_indirectly():
    pkg = Path(__file__).resolve().parents[1] / "obscan"
    todo, reached = list(ALERT_ROOTS), set()
    while todo:
        name = todo.pop()
        path = pkg / f"{name}.py"
        if name in reached or not path.exists():
            continue
        reached.add(name)
        todo.extend(_imports(path))
    assert set(ALERT_ROOTS) <= reached
    assert not reached & NEWS_MODULES, sorted(reached & NEWS_MODULES)
    seen = (_imports(pkg / "controller.py") | _imports(pkg / "newsdesk.py") | _imports(pkg / "news.py")
            | _imports(pkg / "newsimpact.py"))
    assert NEWS_MODULES <= seen  # the check can see them
    importers = {p.stem for p in pkg.glob("*.py") if _imports(p) & NEWS_MODULES} - NEWS_MODULES
    assert importers == {"controller", "telegram"}, importers


def test_source_state_starts_waiting():
    st = SourceState(news.GDELT)
    desk = NewsDesk(NewsBook(None, started=0), [news.GDELT], "live", clock=lambda: 0)
    row = desk.sources(0)[0]
    assert st.reads == 0 and row["state"] == "waiting" and row["time_label"] == "GDELT saw"
    assert row["reading_since"] is None


def test_the_headless_telegram_bot_reads_news_by_its_settings(monkeypatch):
    """`obscan bot`, the way to use Telegram without the app, must not answer /news with "turn it on"."""
    import argparse
    import types

    import obscan.controller as controller_module
    import obscan.settings as settings_module
    from obscan import __main__ as cli

    seen: dict = {}

    class Built(Exception):
        pass

    class FakeController:
        def __init__(self, **kwargs) -> None:
            seen.update(kwargs)
            raise Built

    class FakeStore:
        def load(self):
            return types.SimpleNamespace(telegram=types.SimpleNamespace(enabled=True, bot_token="t", chat_id="1"))

    monkeypatch.setattr(controller_module, "Controller", FakeController)
    monkeypatch.setattr(settings_module, "SettingsStore", FakeStore)
    with pytest.raises(Built):
        cli.cmd_bot(argparse.Namespace())
    assert seen["news_mode"] == "settings"


def test_a_restart_carries_each_source_on_so_items_listed_meanwhile_keep_their_gap():
    """A Settings save restarts the controller and builds a new reader; reading has not really stopped."""
    now = [float(ist(2026, 12, 24, 12, 0, 0))]
    start = int(now[0])
    replies = [NSE_FEED, NSE_FEED.replace(b"01:43:03", b"12:00:20")
               .replace(b"AIATOP_1977_WebXMLFile_20261224_014300534", b"AIATOP_1977_WebXMLFile_20261224_120020000")]

    def get(url: str, validators: dict | None = None) -> bytes:
        now[0] += 3
        return replies.pop(0)

    book, kept = NewsBook(None, started=start), {}
    first = NewsDesk(book, [news.NSE], "live", get=get, clock=lambda: now[0], kept=kept)
    asyncio.run(first.read(first.states[0]))
    now[0] = start + 33  # the restart: a new reader over the same record and the same source states
    again = NewsDesk(book, [news.NSE], "live", get=get, clock=lambda: now[0], kept=kept)
    (row,) = asyncio.run(again.read(again.states[0]))["items"]
    assert again.states[0].reading_since == start + 3
    assert row["published"] == start + 20 and row["gap"] == 16 and not row["backlog"]


# ----- the night's record, for the strategy checks -------------------------------------------------------------
def test_window_reads_every_item_of_a_span_from_the_day_files_not_only_the_screens_cut(tmp_path):
    start = ist(2026, 12, 28, 18, 0, 0)
    book = NewsBook(tmp_path, started=start)
    book.loaded = True
    book.record([item("eve", start + 60), item("late", ist(2026, 12, 29, 8, 30, 0))], start + 120,
                reading_since=start)
    book.record([item("open", ist(2026, 12, 29, 9, 20, 0)), item("none", None)], ist(2026, 12, 29, 9, 21, 0),
                reading_since=start)
    book.items.clear()  # the screens' cut keeps only the newest items in memory
    book.items["mem"] = item("mem", start + 30)
    got = book.window(start, ist(2026, 12, 29, 9, 0, 0), now=ist(2026, 12, 29, 9, 30, 0))
    assert [i.key for i in got] == ["mem", "eve", "late"]  # oldest first; 09:20 is past the end
    again = book.window(start, ist(2026, 12, 29, 9, 30, 0), now=ist(2026, 12, 29, 9, 30, 0))
    assert [i.key for i in again] == ["mem", "eve", "late", "open", "none"]  # "none" by its arrival
    assert NewsBook(None, started=0).window(0, 10, now=5) == []


def test_coverage_chains_unbroken_reads_and_survives_a_restart(tmp_path):
    now = [float(ist(2026, 12, 28, 20, 0, 0))]
    pages: list[list[NewsItem] | None] = []

    def fake_fetch(self, state):
        return pages.pop(0), int(now[0])

    def desk_for() -> NewsDesk:
        book = NewsBook(tmp_path, started=int(now[0]))
        book.loaded = True
        desk = NewsDesk(book, [news.NSE], "live", clock=lambda: now[0])
        desk.load_cover()
        return desk

    import types

    first = desk_for()
    first._fetch_parse = types.MethodType(fake_fetch, first)
    state = first.states[0]
    assert first.coverage("nse") is None
    pages.append([item("a", int(now[0]) - 14 * 3600, "nse")])  # the feed reaches back 14 hours
    asyncio.run(first.read(state))
    since = int(now[0]) - 14 * 3600
    assert first.coverage("nse") == (since, int(now[0])) and first.coverage("et") is None
    now[0] += 30
    pages.append(None)  # unchanged (HTTP 304)
    asyncio.run(first.read(state))
    assert first.coverage("nse") == (since, int(now[0]))
    now[0] += 3600  # a break: the next read starts a new stretch
    pages.append([item("b", int(now[0]) - 5000, "nse")])  # its oldest item reaches back past the last read
    asyncio.run(first.read(state))
    assert first.coverage("nse")[0] == since
    now[0] += 6 * 3600
    pages.append([item("c", int(now[0]) - 600, "nse")])  # it does not: the record starts again
    asyncio.run(first.read(state))
    assert first.coverage("nse") == (int(now[0]) - 600, int(now[0]))
    restart_at = int(now[0])
    assert json.loads((tmp_path / "coverage.json").read_text())["nse"] == [restart_at - 600, restart_at]

    now[0] += 900  # the app restarts; its first read reaches back past the last one before
    second = desk_for()
    second._fetch_parse = types.MethodType(fake_fetch, second)
    pages.append([item("d", restart_at - 60, "nse")])
    asyncio.run(second.read(second.states[0]))
    assert second.coverage("nse") == (restart_at - 600, int(now[0]))
    (tmp_path / "coverage.json").write_text("{broken")
    assert desk_for()._saved_cover == {}
