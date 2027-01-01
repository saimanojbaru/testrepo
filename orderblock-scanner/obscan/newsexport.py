"""The Events tab's Share (0.26.0; the price record since 0.26.1): the last 7 days of saved news as two CSV files.

* ``obscan-news-<from>-to-<to>.csv``: each item the News engine saved (``NewsBook.saved``), with the source's own time
  and the moment this app recorded it.
* ``obscan-news-prices-<from>-to-<to>.csv``: the price record around those items (``NewsPrices.saved``). For each
  stock or index an item named that is on the app's price feed, the price from 2 minutes before the app recorded it to
  30 minutes after, or why there is none. Written only when the days hold a check.

Both files carry ``item_id``, a short name made from the item's key. It is the same in both files and in every export,
so the files join and exports of different weeks merge. Each file replaces the last export's. The phone shares them
and a computer downloads them.

Display only, like the rest of the News tab: it reads the saved items and checks and nothing else, and it feeds no
alert, grade, plan, cost or forward test. A row's May move sectors and live tracker are worked out for the screen, so
neither file holds them.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import logging
import os
import re
from collections.abc import Iterable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .news import ALL_SOURCES, NewsItem
from .newsdesk import KEEP_DAYS, NewsBook
from .newsprice import OFFSETS, OK, NewsPrices, PriceCheck
from .timeutil import IST, ist_day

log = logging.getLogger(__name__)

EXPORT_DAYS = KEEP_DAYS      # today and the six days before: all the phone keeps
FOLDER = "export"            # inside the news folder; it holds the latest export only
NAME = re.compile(r"obscan-news-(?:prices-)?\d{4}-\d{2}-\d{2}-to-\d{4}-\d{2}-\d{2}\.csv")
COLUMNS = ("arrived_ist", "arrived_epoch", "source_time_ist", "source_time_epoch", "gap_sec", "backlog", "source",
           "source_time_is", "kind", "title", "detail", "stocks", "link", "nse_file_time_ist", "item_id")


def _price_column(offset: int) -> str:
    if offset == 0:
        return "price_arrival_min"
    return f"price_{'before' if offset < 0 else 'after'}_{abs(offset) // 60}m"


PRICE_COLUMNS = ("item_id", "arrived_ist", "arrived_epoch", "source", "title", "symbol", "status",
                 *(_price_column(offset) for offset in OFFSETS), "move_before_bps", "move_after_bps",
                 "left_after_2m_bps", "move_total_bps", "cost_bps", "moved", "news_first", "beat_cost")
ERROR = "Could not write the files. Is the phone's storage full?"
_FORMULA = ("=", "+", "-", "@")  # a spreadsheet runs a cell that starts with one of these: such text gets a leading '
_SPACE = re.compile(r"\s+")


def _day(day: int) -> str:
    return (date(1970, 1, 1) + timedelta(days=day)).isoformat()


def _ist(ts: int | None) -> str:
    return "" if ts is None else datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d %H:%M:%S")


def _num(value: int | None) -> str:
    return "" if value is None else str(value)


def _bps(value: float | None) -> str:
    return "" if value is None else f"{value:.1f}"


def _text(value: str) -> str:
    """Text from outside (a feed's headline) as one safe cell: on one line, and never read as a formula."""
    text = _SPACE.sub(" ", value).strip()
    return "'" + text if text.startswith(_FORMULA) else text


def item_id(key: str) -> str:
    """A short name for a news item, made from its key: the same in both files and in every export, and read as text
    by a spreadsheet because it starts with a letter."""
    return "n" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def row(item: NewsItem) -> list[str]:
    """One item's line, in ``COLUMNS`` order. Times are Indian time to the second, epochs are Unix seconds."""
    spec = ALL_SOURCES.get(item.source)
    return [_ist(item.recorded), str(item.recorded), _ist(item.published), _num(item.published), _num(item.gap),
            "yes" if item.backlog else "no", _text(spec.name if spec else item.source),
            _text(spec.time_label if spec else "Source time"), _text(item.kind), _text(item.title), _text(item.text),
            _text(" ".join(item.symbols)), _text(item.link), _ist(item.filed), item_id(item.key)]


def price_row(check: PriceCheck, title: str = "") -> list[str]:
    """One stock's line in the price record, in ``PRICE_COLUMNS`` order. Each price is the last trade the app saw in
    that minute; moves are in basis points (100 bps = 1%). A check without prices (``status`` not ok) leaves the
    numbers and the yes/no columns empty: not known, rather than no."""
    ok = check.status == OK
    spec = ALL_SOURCES.get(check.source)

    def flag(value: bool) -> str:
        return ("yes" if value else "no") if ok else ""

    prices = [f"{price:.2f}" for price in check.prices] if ok else [""] * len(OFFSETS)
    return [item_id(check.key), _ist(check.t0), str(check.t0), _text(spec.name if spec else check.source),
            _text(title), _text(check.symbol), _text(check.status), *prices, _bps(check.before_bps),
            _bps(check.after_bps), _bps(check.left_bps), _bps(check.total_bps), _bps(check.cost_bps) if ok else "",
            flag(check.moved), flag(check.first), flag(check.beat_cost)]


def _write(path: Path, columns: tuple[str, ...], rows: Iterable[list[str]]) -> int:
    """A CSV with ``columns`` as its header, one line per row; returns how many rows it holds."""
    count = 0
    with open(path, "w", encoding="utf-8", newline="") as fh:
        out = csv.writer(fh, lineterminator="\n")
        out.writerow(columns)
        for line in rows:
            out.writerow(line)
            count += 1
    return count


def _news_rows(items: Iterable[NewsItem], wanted: set[str], titles: dict[str, str]) -> Iterator[list[str]]:
    """Each item's line; on the way, the title of each item in ``wanted`` (those with a price check)."""
    for item in items:
        if item.key in wanted:
            titles.setdefault(item.key, item.title)
        yield row(item)


def _held(path: Path, rows: int) -> dict[str, Any]:
    return {"name": path.name, "rows": rows, "bytes": path.stat().st_size} if rows else \
        {"name": None, "rows": 0, "bytes": 0}


def export(book: NewsBook, now: int, prices: NewsPrices | None = None) -> dict[str, Any]:
    """Writes the last ``EXPORT_DAYS`` days of saved items to one CSV in the news folder, in the order they arrived,
    and their price record to a second, in place of the last export, and says what each holds. ``name`` is None when
    nothing is saved (no file is kept then), ``prices["name"]`` when the days hold no price check; ``error`` says why
    the files could not be written."""
    first, last = ist_day(now) - EXPORT_DAYS + 1, ist_day(now)
    view: dict[str, Any] = {"name": None, "rows": 0, "bytes": 0, "from": _day(first), "to": _day(last),
                            "days": EXPORT_DAYS, "error": None, "prices": _held(Path(), 0)}
    if book.folder is None:
        return view
    folder, span = book.folder / FOLDER, f"{_day(first)}-to-{_day(last)}"
    news, record = folder / f"obscan-news-{span}.csv", folder / f"obscan-news-prices-{span}.csv"
    parts = {news: folder / f"{news.name}.part", record: folder / f"{record.name}.part"}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        checks = prices.saved(now, EXPORT_DAYS) if prices is not None else []
        titles: dict[str, str] = {}
        rows = _write(parts[news], COLUMNS, _news_rows(book.saved(now, EXPORT_DAYS), {c.key for c in checks}, titles))
        checked = _write(parts[record], PRICE_COLUMNS, (price_row(c, titles.get(c.key, "")) for c in checks)) \
            if rows and checks else 0
        counts = {news: rows, record: checked}
        for old in folder.iterdir():  # the latest export only: nothing piles up
            if old not in counts and old not in parts.values() and old.is_file():
                old.unlink(missing_ok=True)
        for target, part in parts.items():
            if counts[target]:
                os.replace(part, target)  # in one step: a share still copying today's last export never finds it gone
            else:
                part.unlink(missing_ok=True)
                target.unlink(missing_ok=True)
        return {**view, **_held(news, rows), "prices": _held(record, checked)}
    except OSError:
        log.exception("news: could not write the export")
        for part in parts.values():
            with contextlib.suppress(OSError):  # the folder itself may be what failed
                part.unlink(missing_ok=True)
        return {**view, "error": ERROR}


def path(book: NewsBook, name: str) -> Path | None:
    """A file of the latest export, if ``name`` is its name: nothing else in the app's storage is served or shared."""
    if book.folder is None or not NAME.fullmatch(name):
        return None
    found = book.folder / FOLDER / name
    return found if found.is_file() else None
