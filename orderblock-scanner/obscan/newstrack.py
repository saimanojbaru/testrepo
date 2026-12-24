"""The live tracker on each Events item: a clock since the news came out and, for the stocks it names or may move,
the price from 15 minutes before it to now. It shows whether the market had already moved, is moving, or has not
moved yet, with prices rather than a guess; it never says which way to trade.

Display only, like the rest of the Events tab: it reads prices the app already has and changes no alert, tier,
grade, plan, cost or the forward test (``tests/test_news.py`` checks that no engine module imports it).

The news time is the source's own (when NSE, the outlet or the RBI put it out), or when the app recorded the item if
the source gave none or one after the app's. The price before the news is the last price the feed sent in the minute
before the news minute; for an item that came while the market was shut, the close before it (the next session's
previous close, taken in that session). A minute's price is the last one in it (``PriceBook``), so a move inside the
news minute counts as after the news. Practice items are made up: each is tracked from when it arrived, on the
practice feed's own clock.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from .config import NSE_OPEN_MIN
from .news import NewsItem
from .newsimpact import impact_of, session_of
from .newsprice import MOVE_BPS
from .timeutil import day_start_utc, ist_day, ist_seconds_of_day

PRE_MIN = 15          # the path starts this many minutes before the news
POST_MIN = 60         # and runs this long after the market could first react
SLOTS = PRE_MIN + 1 + POST_MIN  # one price a minute: 15 before, the minute before the news, 60 after
MAX_PRICED = 12       # stocks an item tracks (its May move links, strongest first)
MAX_PATHS = 3         # of them, shown with their path
MARKET = "NIFTY"      # the market's own move since the news, beside the stocks'
FRESH_SEC = 180       # the feed's newest price at most this old: live
RING_SEC = 62 * 60    # the price record reaches this far back (``PriceBook``)
FLAT_BPS = MOVE_BPS   # under 0.2% is no clear move (the price record's line)


class Book(Protocol):
    last: dict[str, float]
    prev: dict[str, float]
    latest: int

    def has(self, symbol: str) -> bool: ...
    def at(self, symbol: str, ts: int) -> float | None: ...
    def minutes(self, symbol: str) -> tuple[tuple[int, float], ...]: ...
    def day_of(self, symbol: str) -> int | None: ...


@dataclass(frozen=True)
class Anchor:
    ref: float             # the last price before the news could move it
    pre: float | None      # PRE_MIN minutes before that (news in market hours only)
    start: int             # the epoch minute the market could first react: the news minute, or the next open's
    shut: bool             # the news came with the market shut: ``ref`` is the close before it


def news_time(item: NewsItem) -> int:
    """When the news came out: the source's own time, unless it gave none or one after the app recorded it."""
    p = item.published
    return p if p is not None and p <= item.recorded else item.recorded


def next_open(ts: int) -> int:
    """The next session's start after ``ts``: 09:15 on a weekday (exchange holidays are not known to the app)."""
    day = ist_day(ts) + (1 if ist_seconds_of_day(ts) >= NSE_OPEN_MIN * 60 else 0)
    while (day + 3) % 7 >= 5:  # 1 Jan 1970 was a Thursday
        day += 1
    return day_start_utc(day) + NSE_OPEN_MIN * 60


def _bps(now: float | None, then: float | None) -> float | None:
    return None if not now or not then else round((now / then - 1) * 1e4, 1)


class NewsTracker:
    """The price before each item's news, kept while the item is on the list, and its path for the first hour."""

    def __init__(self, book: Callable[[], Book | None], practice: bool = False) -> None:
        self.book = book
        self.practice = practice  # made-up items: tracked from their arrival, on the practice feed's clock
        self.anchors: dict[tuple[str, str], Anchor] = {}
        self.paths: dict[tuple[str, str], dict[int, float]] = {}
        self.arrived: dict[str, int] = {}

    # ----- what an item tracks ---------------------------------------------------------------------------------
    @staticmethod
    def linked(item: NewsItem) -> tuple[str, ...]:
        """The stocks and indices the item names or may move, strongest first."""
        return tuple(dict.fromkeys((*item.symbols, *impact_of(item).symbols())))[:MAX_PRICED]

    @classmethod
    def candidates(cls, item: NewsItem) -> tuple[str, ...]:
        """What the tracker prices: the linked stocks, then the market for comparison (only beside a stock)."""
        named = cls.linked(item)
        return named if not named or MARKET in named else (*named, MARKET)

    @staticmethod
    def effects(item: NewsItem) -> dict[str, int]:
        """Which way each linked stock was expected to go: the first link that says so (+1, -1)."""
        out: dict[str, int] = {}
        for link in impact_of(item).links:
            for sym in link.symbols:
                if link.effect and sym not in out:
                    out[sym] = link.effect
        return out

    def _news_at(self, item: NewsItem, book: Book) -> tuple[int | None, bool]:
        """The news on the price clock, and whether the market was shut then. A practice item starts again when the
        practice feed starts a new day (its warm-up replays the day before), so a move never spans two days."""
        if not self.practice:
            t = news_time(item)
            if item.backlog and t == item.recorded:  # out before the app read it, at a time the source did not give
                return None, False
            return t, session_of(t) != "market"
        arrived = self.arrived.get(item.key)
        if book.latest and (arrived is None or ist_day(arrived) != ist_day(book.latest)):
            self._forget(item.key)
            self.arrived[item.key] = arrived = book.latest
        return arrived, False

    def _forget(self, key: str) -> None:
        self.anchors = {k: v for k, v in self.anchors.items() if k[0] != key}
        self.paths = {k: v for k, v in self.paths.items() if k[0] != key}

    # ----- capture: the price before the news, and the path as it comes -----------------------------------------
    def capture(self, items: Iterable[NewsItem], now: int) -> None:
        """Takes the price before each item's news while the price record still reaches it, and adds the minutes
        of each path's window; runs every few seconds and for each new item."""
        book = self.book()
        if book is None:
            return
        clock = book.latest if self.practice else now
        for item in items:
            names = self.candidates(item)
            if not names:
                continue
            t, shut = self._news_at(item, book)
            if t is None:
                continue
            for sym in names:
                key = (item.key, sym)
                anchor = self.anchors.get(key) or self._anchor(book, sym, t, shut, clock)
                if anchor is None:
                    continue
                self.anchors[key] = anchor
                self._grow(book, key, anchor)

    def _anchor(self, book: Book, sym: str, t: int, shut: bool, clock: int) -> Anchor | None:
        if not book.has(sym):
            return None
        if shut:  # the close before the news, once the first session after it is on the book
            opens = next_open(t)
            ref = book.prev.get(sym)
            if book.day_of(sym) != ist_day(opens) or not ref or ref <= 0:
                return None
            return Anchor(ref, None, opens // 60, True)
        if clock - t > RING_SEC - 2 * 60:  # the record no longer reaches the minute before the news
            return None
        before = t if self.practice else t - 60  # practice: the price on arrival; else the minute before the news
        ref = book.at(sym, before)
        if ref is None and not self.practice and ist_seconds_of_day(t) < NSE_OPEN_MIN * 60 + 60:
            ref = book.prev.get(sym)  # news in the opening minute: the close before
        if ref is None or ref <= 0:
            return None
        pre = book.at(sym, before - PRE_MIN * 60)
        return Anchor(ref, pre if pre is not None and pre > 0 else None, before // 60 + 1, False)

    def _grow(self, book: Book, key: tuple[str, str], a: Anchor) -> None:
        lo, hi = a.start - (0 if a.shut else PRE_MIN + 1), a.start + POST_MIN - 1
        if book.latest // 60 > hi + 30:  # the window closed a while ago: nothing new can come
            return
        path = self.paths.setdefault(key, {})
        for minute, price in book.minutes(key[1]):
            if lo <= minute <= hi and price > 0:
                path[minute] = price

    def prune(self, keys: Iterable[str]) -> None:
        """Forgets items no longer on the list."""
        keep = set(keys)
        self.anchors = {k: v for k, v in self.anchors.items() if k[0] in keep}
        self.paths = {k: v for k, v in self.paths.items() if k[0] in keep}
        self.arrived = {k: v for k, v in self.arrived.items() if k in keep}

    # ----- what a screen shows ------------------------------------------------------------------------------------
    def feed_state(self, now: int) -> dict[str, Any]:
        """Whether prices are moving now: live, the market shut (with the next open), stale, or no feed."""
        book = self.book()
        if book is None:
            return {"feed": "none", "opens": None}
        if self.practice:
            return {"feed": "live", "opens": None}
        if session_of(now) != "market":
            return {"feed": "shut", "opens": next_open(now)}
        return {"feed": "live" if now - book.latest <= FRESH_SEC else "stale", "opens": None}

    def track(self, item: NewsItem, now: int, *, paths: bool = True) -> dict[str, Any]:
        """One row's tracker: the news time for the clock, and each priced stock's move since the news, in the 15
        minutes before it and today, with the path of the first hour for the strongest few (``paths``: the list's
        rows leave them out, the screen's refresh of the rows in view brings them); ``moves`` gives every priced
        stock's numbers for the May move lines."""
        t0 = item.recorded if self.practice else news_time(item)  # practice: prices and clock from its arrival
        out: dict[str, Any] = {"t0": t0, "basis": "source" if t0 == item.published and not self.practice else "app",
                               **self.feed_state(now), "stocks": [], "market": None, "moves": {}}
        book = self.book()
        names = self.candidates(item)
        if book is None or not names:
            return out
        self.capture((item,), now)  # the price before the news, if the list's pass has not taken it yet
        t, shut = self._news_at(item, book)
        effects, linked = self.effects(item), set(self.linked(item))
        for sym in names:
            if not book.has(sym):
                continue
            a = self.anchors.get((item.key, sym))
            last = book.last.get(sym)
            row = {"symbol": sym, "since": _bps(last, a.ref) if a else None, "day": _bps(last, book.prev.get(sym))}
            if sym not in linked:  # the market, for comparison
                out["market"] = row
                continue
            out["moves"][sym] = row
            if len(out["stocks"]) < MAX_PATHS:
                out["stocks"].append({**row, "pre": _bps(a.ref, a.pre) if a and a.pre else None,
                                      "effect": effects.get(sym, 0), "state": self._state(book, row, a, t, shut, sym),
                                      "path": self._path((item.key, sym), a) if a and paths else None})
        if not out["stocks"]:
            out["market"] = None
        return out

    def _state(self, book: Book, row: dict[str, Any], a: Anchor | None, t: int | None, shut: bool, sym: str) -> str:
        if a is None:
            waiting = t is not None and shut and (book.day_of(sym) or 0) < ist_day(next_open(t))
            return "waits" if waiting else "no ref"
        since = row["since"]
        if since is None:
            return "no price"
        return "flat" if abs(since) < FLAT_BPS else "moved"

    def _path(self, key: tuple[str, str], a: Anchor) -> dict[str, Any] | None:
        """bps from the price before the news, a minute a slot from 15 minutes before it to an hour after; the slot
        before the news is 0 by definition. A minute with no trade is null."""
        points = self.paths.get(key) or {}
        base = a.start - PRE_MIN - 1
        values: list[float | None] = [None] * SLOTS
        values[PRE_MIN] = 0.0
        for minute, price in points.items():
            i = minute - base
            if 0 <= i < SLOTS and i != PRE_MIN:
                values[i] = round((price / a.ref - 1) * 1e4, 1)
        while len(values) > PRE_MIN + 1 and values[-1] is None:
            values.pop()
        return {"values": values, "mark": PRE_MIN, "slots": SLOTS}


def clock_text(sec: int) -> str:
    """How long ago, as the tracker's clock writes it: "4:32", "1:04:32", "2 d 3 h"."""
    sec = max(0, int(sec))
    if sec >= 86400:
        return f"{sec // 86400} d {sec % 86400 // 3600} h"
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def track_text(track: dict[str, Any] | None, now: int) -> str:
    """The tracker in one line for Telegram: "out 4:32 · BPCL +0.42% since (15 min before +0.05%) · NIFTY +0.10%"."""
    if not track:
        return ""
    parts = [f"out {clock_text(now - track['t0'])}"]
    for s in track.get("stocks", []):
        if s["since"] is not None:
            pre = f" (15 min before {_pct(s['pre'])})" if s.get("pre") is not None else ""
            parts.append(f"{s['symbol']} {_pct(s['since'])} since{pre}")
        elif s["state"] == "waits":
            parts.append(f"{s['symbol']}: from the open")
    market = track.get("market")
    if market and market.get("since") is not None:
        parts.append(f"market {market['symbol']} {_pct(market['since'])}")
    return " · ".join(parts) if len(parts) > 1 else ""


def _pct(bps: float | None) -> str:
    return "?" if bps is None else f"{bps / 100:+.2f}%"
