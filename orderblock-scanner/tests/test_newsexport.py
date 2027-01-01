"""The Events tab's Share (0.26.0): the last 7 days of saved news as one CSV, with each item's source time and the
moment the app recorded it; what it leaves out, how it keeps outside text from running in a spreadsheet, the one file
it keeps, and the routes that make it, download it and refuse anything else."""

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
from obscan.news import NewsItem
from obscan.newsdesk import NewsBook
from obscan.newsexport import COLUMNS, EXPORT_DAYS, export
from obscan.server import create_app
from obscan.settings import SettingsStore

IST = timezone(timedelta(hours=5, minutes=30))


def ist(*args: int) -> int:
    return int(datetime(*args, tzinfo=IST).timestamp())  # type: ignore[misc]


NOW = ist(2027, 1, 1, 18, 40, 0)  # a Friday evening: the export runs from Sat 26 Dec to today


def headline(key: str, published: int | None, title: str = "A headline", source: str = "et") -> NewsItem:
    return NewsItem(key, source, "headline", title, "", f"https://example.in/{key}", published)


def saved(folder: Path, day: str, *items: NewsItem) -> None:
    """Day files as the News engine writes them (one JSON line per item, filed under the day it arrived)."""
    with open(folder / f"{day}.jsonl", "a", encoding="utf-8") as fh:
        for item in items:
            fh.write(json.dumps(asdict(item)) + "\n")


def read(view: dict, folder: Path) -> list[dict[str, str]]:
    text = (folder / "export" / view["name"]).read_text(encoding="utf-8")
    assert text.count("\n") == view["rows"] + 1  # one line per item, the header first: no cell spans two lines
    reader = csv.DictReader(io.StringIO(text))
    assert tuple(reader.fieldnames or ()) == COLUMNS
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
                    "to": "2027-01-01", "days": 7, "error": None}
    rows = read(view, tmp_path)
    assert [r["title"] for r in rows] == ["A headline", "Infosys Limited", "A headline", "A headline"]
    assert [r["arrived_ist"][:10] for r in rows] == ["2026-12-26", "2027-01-01", "2027-01-01", "2027-01-01"]
    assert rows[1] == {
        "arrived_ist": "2027-01-01 13:05:09", "arrived_epoch": str(ist(2027, 1, 1, 13, 5, 9)),
        "source_time_ist": "2027-01-01 13:04:58", "source_time_epoch": str(ist(2027, 1, 1, 13, 4, 58)),
        "gap_sec": "11", "backlog": "no", "source": "NSE filings", "source_time_is": "NSE published",
        "kind": "filing", "title": "Infosys Limited", "detail": "Outcome of Board Meeting", "stocks": "INFY",
        "link": "https://nse.in/f1.pdf", "nse_file_time_ist": "2027-01-01 13:04:11"}
    assert (rows[2]["source_time_ist"], rows[2]["source_time_epoch"], rows[2]["gap_sec"]) == ("", "", "")  # no time
    assert (rows[3]["backlog"], rows[3]["gap_sec"], rows[3]["source"], rows[3]["source_time_is"]) == (
        "yes", "5400", "GDELT", "GDELT saw")  # out before the app was reading: its gap is not the source's delay
    assert rows[0]["arrived_ist"] == "2026-12-26 00:05:00" and EXPORT_DAYS == 7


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


def test_nothing_saved_writes_no_file_and_only_the_latest_export_is_kept(tmp_path):
    book = NewsBook(tmp_path, started=NOW)
    (tmp_path / "export").mkdir()
    (tmp_path / "export" / "obscan-news-2026-12-26-to-2027-01-01.csv").write_text("an export from earlier")
    assert export(book, NOW)["name"] is None and not any((tmp_path / "export").iterdir())  # nothing saved now
    assert export(NewsBook(None, started=NOW), NOW) == {
        "name": None, "rows": 0, "bytes": 0, "from": "2026-12-26", "to": "2027-01-01", "days": 7, "error": None}
    saved(tmp_path, "2027-01-01", NewsItem(**{**asdict(headline("a", NOW - 100)), "recorded": NOW - 90}))
    (tmp_path / "export" / "obscan-news-2026-12-25-to-2026-12-31.csv.part").write_text("half a row")  # a crash
    today = export(book, NOW)
    tomorrow = export(book, NOW + 86400)
    assert (today["rows"], tomorrow["rows"]) == (1, 1)
    assert sorted(p.name for p in (tmp_path / "export").iterdir()) == ["obscan-news-2026-12-27-to-2027-01-02.csv"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["2027-01-01.jsonl", "export"]  # the record is untouched


def test_only_the_latest_export_is_found_and_only_by_its_exact_name(tmp_path):
    book = NewsBook(tmp_path, started=NOW)
    saved(tmp_path, "2027-01-01", NewsItem(**{**asdict(headline("a", None)), "recorded": NOW - 5}))
    name = export(book, NOW)["name"]
    assert newsexport.path(book, name) == tmp_path / "export" / name
    for bad in ("2027-01-01.jsonl", "../2027-01-01.jsonl", f"{name}\n", f"{name}.part", f"../export/{name}",
                "obscan-news-2026-12-25-to-2026-12-31.csv"):
        assert newsexport.path(book, bad) is None, bad
    assert newsexport.path(NewsBook(None, started=NOW), name) is None


def test_a_file_that_cannot_be_written_is_reported_and_leaves_nothing_behind(tmp_path):
    saved(tmp_path, "2027-01-01", NewsItem(**{**asdict(headline("a", None)), "recorded": NOW - 5}))
    (tmp_path / "export").write_text("in the way")  # the folder cannot be made
    view = export(NewsBook(tmp_path, started=NOW), NOW)
    assert view["name"] is None and view["error"] == "Could not write the file. Is the phone's storage full?"


def test_the_share_route_writes_the_export_and_the_desktop_downloads_it_by_name_only(tmp_path):
    news = tmp_path / "news"
    news.mkdir()
    import time
    now = int(time.time())
    day = datetime.fromtimestamp(now, IST).date().isoformat()
    saved(news, day, NewsItem(**{**asdict(headline("a", now - 70, "Rupee, steady")), "recorded": now - 60}))
    (tmp_path / "secret.csv").write_text("never", encoding="utf-8")

    async def body() -> tuple[dict, dict]:
        quiet = Controller()  # no settings: nothing is saved, so nothing is exported
        empty = await quiet.dispatch("POST", "/api/news/export", {})
        phone = Controller(store=SettingsStore(tmp_path / "settings.json"))
        return empty, await phone.dispatch("POST", "/api/news/export", {})

    empty, view = asyncio.run(body())
    assert empty["name"] is None and empty["rows"] == 0
    assert view["rows"] == 1 and view["to"] == day
    app = create_app(store=SettingsStore(tmp_path / "settings.json"))
    with TestClient(app) as client:
        res = client.get(f"/api/news/files/{view['name']}")
        assert res.status_code == 200 and res.headers["content-type"].startswith("text/csv")
        assert f'filename="{view["name"]}"' in res.headers["content-disposition"]
        assert res.text.splitlines()[0] == ",".join(COLUMNS) and '"Rupee, steady"' in res.text
        for bad in (f"{day}.jsonl", "..%2Fsecret.csv", "%2E%2E%2Fsettings.json", "obscan-news-x-to-y.csv"):
            assert client.get(f"/api/news/files/{bad}").status_code == 404, bad
