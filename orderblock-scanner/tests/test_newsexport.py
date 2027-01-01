"""The Events tab's Share: the last 7 days of saved news as one CSV, with each item's source time and the moment the app
recorded it (0.26.0), and their price record as a second CSV that joins it by item_id (0.26.1); what they leave out,
how they keep outside text from running in a spreadsheet, the files they keep, and the routes that make them, download
them and refuse anything else."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from obscan import newsexport
from obscan.controller import Controller
from obscan.news import ALL_SOURCES, NewsItem
from obscan.newsdesk import NewsBook
from obscan.newsexport import COLUMNS, EXPORT_DAYS, PRICE_COLUMNS, export, item_id
from obscan.newsprice import CLOSED, NO_PRICE, OFF_FEED, OK, NewsPrices, PriceCheck
from obscan.server import create_app
from obscan.settings import SettingsStore

IST = timezone(timedelta(hours=5, minutes=30))
NO_FILE = {"name": None, "rows": 0, "bytes": 0}


def ist(*args: int) -> int:
    return int(datetime(*args, tzinfo=IST).timestamp())  # type: ignore[misc]


NOW = ist(2027, 1, 1, 18, 40, 0)  # a Friday evening: the export runs from Sat 26 Dec to today


def headline(key: str, published: int | None, title: str = "A headline", source: str = "et") -> NewsItem:
    return NewsItem(key, source, "headline", title, "", f"https://example.in/{key}", published)


def arrived(key: str, at: int, title: str = "A headline", symbols: tuple[str, ...] = ()) -> NewsItem:
    """An item as the News engine saved it: recorded at ``at``, published 30 s before."""
    return NewsItem(key, "et", "headline", title, "", f"https://example.in/{key}", at - 30, None, symbols, at)


def saved(folder: Path, day: str, *items: NewsItem) -> None:
    """Day files as the News engine writes them (one JSON line per item, filed under the day it arrived)."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / f"{day}.jsonl", "a", encoding="utf-8") as fh:
        for item in items:
            fh.write(json.dumps(asdict(item)) + "\n")


def checked(folder: Path, day: str, *checks: PriceCheck) -> None:
    """Day files as the price record writes them (one JSON line per check, filed under the day it was made)."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / f"{day}.jsonl", "a", encoding="utf-8") as fh:
        for check in checks:
            fh.write(json.dumps(asdict(check)) + "\n")


def read(view: dict, folder: Path, columns: tuple[str, ...] = COLUMNS) -> list[dict[str, str]]:
    text = (folder / "export" / view["name"]).read_text(encoding="utf-8")
    assert text.count("\n") == view["rows"] + 1  # one line per row, the header first: no cell spans two lines
    reader = csv.DictReader(io.StringIO(text))
    assert tuple(reader.fieldnames or ()) == columns
    return list(reader)


def test_the_export_holds_the_last_seven_days_with_both_times_in_the_order_they_arrived(tmp_path):
    book = NewsBook(tmp_path, started=NOW)
    book.loaded = True
    start = ist(2026, 12, 25, 21, 0, 0)  # a day too old: Friday 25 Dec, the eighth day back
    book.record([headline("old", start - 60)], start, reading_since=start - 3600)
    first = ist(2026, 12, 26, 0, 5, 0)   # just after midnight on the first day kept
    book.record([headline("first", first - 90)], first, reading_since=first - 3600)
    filing = NewsItem("f1", "nse", "filing", "Infosys Limited", "Outcome of Board Meeting", "https://nse.in/f1.pdf",
                      ist(2027, 1, 1, 13, 4, 58), filed=ist(2027, 1, 1, 13, 4, 11), symbols=("INFY",))
    book.record([filing, headline("no-time", None)], ist(2027, 1, 1, 13, 5, 9), reading_since=first)
    late = ist(2027, 1, 1, 18, 30, 0)   # the app began reading at 18:30: this item was already out
    book.record([headline("late", ist(2027, 1, 1, 17, 0, 0), source="gdelt")], late, reading_since=late)

    view = export(book, NOW)
    assert view == {"name": "obscan-news-2026-12-26-to-2027-01-01.csv", "rows": 4,
                    "bytes": (tmp_path / "export" / view["name"]).stat().st_size, "from": "2026-12-26",
                    "to": "2027-01-01", "days": 7, "error": None, "prices": NO_FILE}
    rows = read(view, tmp_path)
    assert [r["title"] for r in rows] == ["A headline", "Infosys Limited", "A headline", "A headline"]
    assert [r["arrived_ist"][:10] for r in rows] == ["2026-12-26", "2027-01-01", "2027-01-01", "2027-01-01"]
    assert rows[1] == {
        "arrived_ist": "2027-01-01 13:05:09", "arrived_epoch": str(ist(2027, 1, 1, 13, 5, 9)),
        "source_time_ist": "2027-01-01 13:04:58", "source_time_epoch": str(ist(2027, 1, 1, 13, 4, 58)),
        "gap_sec": "11", "backlog": "no", "source": "NSE filings", "source_time_is": "NSE published",
        "kind": "filing", "title": "Infosys Limited", "detail": "Outcome of Board Meeting", "stocks": "INFY",
        "link": "https://nse.in/f1.pdf", "nse_file_time_ist": "2027-01-01 13:04:11", "item_id": item_id("f1")}
    assert (rows[2]["source_time_ist"], rows[2]["source_time_epoch"], rows[2]["gap_sec"]) == ("", "", "")  # no time
    assert (rows[3]["backlog"], rows[3]["gap_sec"], rows[3]["source"], rows[3]["source_time_is"]) == (
        "yes", "5400", "GDELT", "GDELT saw")  # out before the app was reading: its gap is not the source's delay
    assert rows[0]["arrived_ist"] == "2026-12-26 00:05:00" and EXPORT_DAYS == 7


def test_an_item_id_is_short_fixed_and_read_as_text():
    assert item_id("web:example.in/markets/a") == item_id("web:example.in/markets/a") != item_id("web:example.in/b")
    ids = {item_id(f"nse:/corporate/{i}.xml") for i in range(5000)}
    assert len(ids) == 5000 and all(len(i) == 13 and i[0] == "n" and int(i[1:], 16) >= 0 for i in ids)
    assert item_id("f1") == "n3f524cdc07a1"  # fixed across exports and versions: a week's files merge with the next


def test_an_item_saved_again_after_a_restart_is_listed_once_at_its_first_arrival(tmp_path):
    again = headline("k", ist(2026, 12, 30, 9, 59, 0))
    saved(tmp_path, "2026-12-31", NewsItem(**{**asdict(again), "recorded": ist(2026, 12, 31, 8, 0, 0)}))
    saved(tmp_path, "2026-12-30", NewsItem(**{**asdict(again), "recorded": ist(2026, 12, 30, 10, 0, 0)}),
          NewsItem(**{**asdict(headline("b", None)), "recorded": ist(2026, 12, 30, 9, 0, 0)}))  # out of order on disk
    rows = read(export(NewsBook(tmp_path, started=NOW), NOW), tmp_path)
    assert [(r["arrived_ist"], r["title"]) for r in rows] == [("2026-12-30 09:00:00", "A headline"),
                                                             ("2026-12-30 10:00:00", "A headline")]
    assert rows[1]["gap_sec"] == "60"


def test_outside_text_cannot_run_as_a_formula_and_stays_on_one_line(tmp_path):
    titles = ['=HYPERLINK("http://x.example","Click")', "+91 call", "-5% slump at open", "@channel", "  =1+1",
              "two\nlines\tand a tab", 'Sensex, Nifty "rally"']
    at = ist(2027, 1, 1, 10, 0, 0)
    items = [NewsItem(**{**asdict(headline(f"t{i}", at - 12, t)), "recorded": at + i}) for i, t in enumerate(titles)]
    saved(tmp_path, "2027-01-01", *items)
    rows = read(export(NewsBook(tmp_path, started=NOW), NOW), tmp_path)
    assert [r["title"] for r in rows] == ["'=HYPERLINK(\"http://x.example\",\"Click\")", "'+91 call",
                                          "'-5% slump at open", "'@channel", "'=1+1", "two lines and a tab",
                                          'Sensex, Nifty "rally"']
    assert rows[0]["gap_sec"] == "12" and rows[6]["gap_sec"] == "18"
    behind = NewsItem(**{**asdict(headline("clock", at + 30)), "recorded": at + 18})  # a phone clock running slow
    assert newsexport.row(behind)[4] == "-12"  # the app's own numbers are left as numbers


def test_the_price_record_is_a_second_file_that_joins_the_news_by_item_id(tmp_path):
    book, record = NewsBook(tmp_path / "news", started=NOW), NewsPrices(tmp_path / "newsprice", lambda: None)
    t1, t2 = ist(2026, 12, 31, 10, 0, 0), ist(2027, 1, 1, 11, 30, 0)
    saved(tmp_path / "news", "2026-12-31", arrived("web:a", t1, "Infosys wins a deal", ("INFY", "TCS")))
    saved(tmp_path / "news", "2027-01-01", arrived("web:b", t2, "=SBI cuts rates, a surprise", ("SBIN",)),
          arrived("web:quiet", t2 + 5))
    checked(tmp_path / "newsprice", "2026-12-26",  # made just after midnight, for an item from the day before
            PriceCheck("web:old", "et", "INFY", ist(2026, 12, 25, 23, 59, 0), CLOSED))
    checked(tmp_path / "newsprice", "2026-12-31",
            PriceCheck("web:a", "et", "INFY", t1, OK, (100.0, 100.5, 101.0, 101.5, 102.0, 103.0), 12.34),
            PriceCheck("web:a", "et", "TCS", t1, OFF_FEED))
    checked(tmp_path / "newsprice", "2027-01-01", PriceCheck("web:gone", "cnbc", "ITC", t2 + 60, NO_PRICE),
            PriceCheck("web:b", "et", "SBIN", t2, CLOSED), PriceCheck("web:b", "et", "SBIN", t2, CLOSED))  # twice
    with open(tmp_path / "newsprice" / "2027-01-01.jsonl", "a", encoding="utf-8") as fh:
        fh.write("not json\n")  # a damaged line is skipped

    view = export(book, NOW, record)
    name = "obscan-news-prices-2026-12-26-to-2027-01-01.csv"
    assert view["rows"] == 3 and view["prices"] == {"name": name, "rows": 4,
                                                    "bytes": (tmp_path / "news" / "export" / name).stat().st_size}
    news_ids = {r["title"]: r["item_id"] for r in read(view, tmp_path / "news")}
    rows = read(view["prices"], tmp_path / "news", PRICE_COLUMNS)
    assert PRICE_COLUMNS[7:13] == ("price_before_2m", "price_arrival_min", "price_after_2m", "price_after_5m",
                                   "price_after_10m", "price_after_30m")
    assert [(r["symbol"], r["status"]) for r in rows] == [("INFY", "ok"), ("TCS", "off feed"), ("SBIN", "closed"),
                                                          ("ITC", "no price")]  # in arrival order; a day too old out
    assert rows[0] == {
        "item_id": news_ids["Infosys wins a deal"], "arrived_ist": "2026-12-31 10:00:00", "arrived_epoch": str(t1),
        "source": ALL_SOURCES["et"].name, "title": "Infosys wins a deal", "symbol": "INFY", "status": "ok",
        "price_before_2m": "100.00", "price_arrival_min": "100.50", "price_after_2m": "101.00",
        "price_after_5m": "101.50", "price_after_10m": "102.00", "price_after_30m": "103.00",
        "move_before_bps": "50.0", "move_after_bps": "248.8", "left_after_2m_bps": "198.0", "move_total_bps": "300.0",
        "cost_bps": "12.3", "moved": "yes", "news_first": "yes", "beat_cost": "yes"}
    no_prices = {k: v for k, v in rows[1].items() if k not in ("item_id", "arrived_ist", "arrived_epoch", "source",
                                                               "title", "symbol", "status")}
    assert set(no_prices.values()) == {""}  # no price, so nothing known: not "no"
    assert rows[2]["item_id"] == news_ids["'=SBI cuts rates, a surprise"] and rows[2]["title"].startswith("'=")
    assert (rows[3]["item_id"], rows[3]["title"], rows[3]["source"]) == (item_id("web:gone"), "", "CNBC-TV18")


def test_the_second_file_comes_only_with_a_check_and_only_beside_the_first(tmp_path):
    book, record = NewsBook(tmp_path / "news", started=NOW), NewsPrices(tmp_path / "newsprice", lambda: None)
    checked(tmp_path / "newsprice", "2027-01-01", PriceCheck("web:a", "et", "INFY", NOW - 60, CLOSED))
    view = export(book, NOW, record)  # a check, but no saved news: no file at all
    assert (view["name"], view["prices"]) == (None, NO_FILE) and not any((tmp_path / "news" / "export").iterdir())
    saved(tmp_path / "news", "2027-01-01", arrived("web:b", NOW - 30))
    (tmp_path / "newsprice" / "2027-01-01.jsonl").unlink()
    earlier = tmp_path / "news" / "export" / "obscan-news-prices-2026-12-26-to-2027-01-01.csv"
    earlier.write_text("an earlier record of the same days")
    view = export(book, NOW, record)
    assert view["rows"] == 1 and view["prices"] == NO_FILE and not earlier.exists()
    assert export(book, NOW, NewsPrices(None, lambda: None))["prices"] == NO_FILE  # no record on a computer


def test_nothing_saved_writes_no_file_and_only_the_latest_export_is_kept(tmp_path):
    book = NewsBook(tmp_path, started=NOW)
    (tmp_path / "export").mkdir()
    (tmp_path / "export" / "obscan-news-2026-12-26-to-2027-01-01.csv").write_text("an export from earlier")
    assert export(book, NOW)["name"] is None and not any((tmp_path / "export").iterdir())  # nothing saved now
    assert export(NewsBook(None, started=NOW), NOW) == {
        "name": None, "rows": 0, "bytes": 0, "from": "2026-12-26", "to": "2027-01-01", "days": 7, "error": None,
        "prices": NO_FILE}
    saved(tmp_path, "2027-01-01", NewsItem(**{**asdict(headline("a", NOW - 100)), "recorded": NOW - 90}))
    (tmp_path / "export" / "obscan-news-2026-12-25-to-2026-12-31.csv.part").write_text("half a row")  # a crash
    (tmp_path / "export" / "obscan-news-prices-2026-12-25-to-2026-12-31.csv").write_text("last week's record")
    today = export(book, NOW)
    tomorrow = export(book, NOW + 86400)
    assert (today["rows"], tomorrow["rows"]) == (1, 1)
    assert sorted(p.name for p in (tmp_path / "export").iterdir()) == ["obscan-news-2026-12-27-to-2027-01-02.csv"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["2027-01-01.jsonl", "export"]  # the record is untouched


def test_only_the_latest_export_is_found_and_only_by_its_exact_name(tmp_path):
    book, record = NewsBook(tmp_path / "news", started=NOW), NewsPrices(tmp_path / "newsprice", lambda: None)
    saved(tmp_path / "news", "2027-01-01", arrived("web:a", NOW - 5, symbols=("INFY",)))
    checked(tmp_path / "newsprice", "2027-01-01", PriceCheck("web:a", "et", "INFY", NOW - 5, CLOSED))
    view = export(book, NOW, record)
    name, prices = view["name"], view["prices"]["name"]
    assert newsexport.path(book, name) == tmp_path / "news" / "export" / name
    assert newsexport.path(book, prices) == tmp_path / "news" / "export" / prices
    for bad in ("2027-01-01.jsonl", "../2027-01-01.jsonl", f"{name}\n", f"{name}.part", f"../export/{name}",
                "obscan-news-2026-12-25-to-2026-12-31.csv", f"{prices}.part", "obscan-news-prices-x-to-y.csv",
                "obscan-news-price-2026-12-26-to-2027-01-01.csv", "../newsprice/2027-01-01.jsonl"):
        assert newsexport.path(book, bad) is None, bad
    assert newsexport.path(NewsBook(None, started=NOW), name) is None


def test_a_file_that_cannot_be_written_is_reported_and_leaves_nothing_behind(tmp_path):
    saved(tmp_path, "2027-01-01", NewsItem(**{**asdict(headline("a", None)), "recorded": NOW - 5}))
    (tmp_path / "export").write_text("in the way")  # the folder cannot be made
    view = export(NewsBook(tmp_path, started=NOW), NOW)
    assert view["name"] is None and view["error"] == newsexport.ERROR == (
        "Could not write the files. Is the phone's storage full?")


def test_the_share_route_writes_both_files_and_the_desktop_downloads_them_by_name_only(tmp_path):
    import time
    now = int(time.time())
    day = datetime.fromtimestamp(now, IST).date().isoformat()
    saved(tmp_path / "news", day, arrived("web:a", now - 60, "Rupee, steady", ("RELIANCE",)))
    checked(tmp_path / "newsprice", day, PriceCheck("web:a", "et", "RELIANCE", now - 60, CLOSED))
    (tmp_path / "secret.csv").write_text("never", encoding="utf-8")

    async def body() -> tuple[dict, dict]:
        quiet = Controller()  # no settings: nothing is saved, so nothing is exported
        empty = await quiet.dispatch("POST", "/api/news/export", {})
        phone = Controller(store=SettingsStore(tmp_path / "settings.json"))
        return empty, await phone.dispatch("POST", "/api/news/export", {})

    empty, view = asyncio.run(body())
    assert empty["name"] is None and empty["rows"] == 0 and empty["prices"] == NO_FILE
    assert view["rows"] == 1 and view["to"] == day and view["prices"]["rows"] == 1
    app = create_app(store=SettingsStore(tmp_path / "settings.json"))
    with TestClient(app) as client:
        for name, columns in ((view["name"], COLUMNS), (view["prices"]["name"], PRICE_COLUMNS)):
            res = client.get(f"/api/news/files/{name}")
            assert res.status_code == 200 and res.headers["content-type"].startswith("text/csv")
            assert f'filename="{name}"' in res.headers["content-disposition"]
            assert res.text.splitlines()[0] == ",".join(columns) and '"Rupee, steady"' in res.text
        for bad in (f"{day}.jsonl", "..%2Fsecret.csv", "%2E%2E%2Fsettings.json", "obscan-news-x-to-y.csv",
                    "..%2F..%2Fnewsprice%2F" + f"{day}.jsonl"):
            assert client.get(f"/api/news/files/{bad}").status_code == 404, bad
