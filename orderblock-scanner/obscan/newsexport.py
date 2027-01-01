"""The Events tab's Share (0.26.0): the last 7 days of saved news items as one CSV, each with the source's own time and
the moment this app recorded it, as the News engine saved them (``NewsBook.saved``). It is written to one file in the
news folder, and the next export replaces it. The phone shares that file and a computer downloads it.

Display only, like the rest of the News tab: it reads the saved items and nothing else, and it feeds no alert, grade,
plan, cost or forward test. It holds the items as they were saved. A row's May move sectors and live tracker are
worked out for the screen, and the price record around each item is saved apart (``obscan.newsprice``), so the file
holds none of them.
"""

from __future__ import annotations

import contextlib
import csv
import logging
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .news import ALL_SOURCES, NewsItem
from .newsdesk import KEEP_DAYS, NewsBook
from .timeutil import IST, ist_day

log = logging.getLogger(__name__)

EXPORT_DAYS = KEEP_DAYS      # today and the six days before: all the phone keeps
FOLDER = "export"            # inside the news folder; it holds the latest export only
NAME = re.compile(r"obscan-news-\d{4}-\d{2}-\d{2}-to-\d{4}-\d{2}-\d{2}\.csv")
COLUMNS = ("arrived_ist", "arrived_epoch", "source_time_ist", "source_time_epoch", "gap_sec", "backlog", "source",
           "source_time_is", "kind", "title", "detail", "stocks", "link", "nse_file_time_ist")
_FORMULA = ("=", "+", "-", "@")  # a spreadsheet runs a cell that starts with one of these: such text gets a leading '
_SPACE = re.compile(r"\s+")


def _day(day: int) -> str:
    return (date(1970, 1, 1) + timedelta(days=day)).isoformat()


def _ist(ts: int | None) -> str:
    return "" if ts is None else datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d %H:%M:%S")


def _num(value: int | None) -> str:
    return "" if value is None else str(value)


def _text(value: str) -> str:
    """Text from outside (a feed's headline) as one safe cell: on one line, and never read as a formula."""
    text = _SPACE.sub(" ", value).strip()
    return "'" + text if text.startswith(_FORMULA) else text


def row(item: NewsItem) -> list[str]:
    """One item's line, in ``COLUMNS`` order. Times are Indian time to the second, epochs are Unix seconds."""
    spec = ALL_SOURCES.get(item.source)
    return [_ist(item.recorded), str(item.recorded), _ist(item.published), _num(item.published), _num(item.gap),
            "yes" if item.backlog else "no", _text(spec.name if spec else item.source),
            _text(spec.time_label if spec else "Source time"), _text(item.kind), _text(item.title), _text(item.text),
            _text(" ".join(item.symbols)), _text(item.link), _ist(item.filed)]


def export(book: NewsBook, now: int) -> dict[str, Any]:
    """Writes the last ``EXPORT_DAYS`` days of saved items to one CSV in the news folder, in the order they arrived,
    in place of the last export, and says what it holds. ``name`` is None when nothing is saved (no file is kept
    then); ``error`` says why a file could not be written."""
    first, last = ist_day(now) - EXPORT_DAYS + 1, ist_day(now)
    view: dict[str, Any] = {"name": None, "rows": 0, "bytes": 0, "from": _day(first), "to": _day(last),
                            "days": EXPORT_DAYS, "error": None}
    if book.folder is None:
        return view
    folder = book.folder / FOLDER
    name = f"obscan-news-{_day(first)}-to-{_day(last)}.csv"
    part, target = folder / f"{name}.part", folder / name
    rows = 0
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with open(part, "w", encoding="utf-8", newline="") as fh:
            out = csv.writer(fh, lineterminator="\n")
            out.writerow(COLUMNS)
            for item in book.saved(now, EXPORT_DAYS):
                out.writerow(row(item))
                rows += 1
        for old in folder.iterdir():  # the latest export only: nothing piles up
            if old not in (part, target) and old.is_file():
                old.unlink(missing_ok=True)
        if not rows:
            part.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            return view
        os.replace(part, target)  # in one step: a share still copying today's last export never finds it missing
        return {**view, "name": name, "rows": rows, "bytes": target.stat().st_size}
    except OSError:
        log.exception("news: could not write the export")
        with contextlib.suppress(OSError):  # the folder itself may be what failed
            part.unlink(missing_ok=True)
        return {**view, "error": "Could not write the file. Is the phone's storage full?"}


def path(book: NewsBook, name: str) -> Path | None:
    """The latest export, if ``name`` is its name: nothing else in the app's storage is served or shared."""
    if book.folder is None or not NAME.fullmatch(name):
        return None
    found = book.folder / FOLDER / name
    return found if found.is_file() else None
