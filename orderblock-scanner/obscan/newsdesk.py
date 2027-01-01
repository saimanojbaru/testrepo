"""The News tab's engine: reads each source on its own clock and records each new item with the moment it
arrived. It keeps the day on disk, so a restart never re-times an item, and pushes new items to the screens.

Display only, like ``obscan.news``: nothing here feeds an alert, a grade, a plan, a cost or the forward test.

Recorded = the moment a source's reply reached the app (stamped in the reading thread, so a busy app does
not delay it). Gap = recorded - the source's own time: the source's delay in listing the item, plus up to one
read interval of this app. The phone's clock is the ruler: a phone clock that runs fast or slow shifts every
gap by the same amount. Items already out before the app began reading a source (the app starting, the
source switched on, or reading resuming after a break such as no network) are backlog: their gap says how
long the app was not reading, not how late the news came, so the typical gap leaves them out.

With a price record (``obscan.newsprice``, live news only) each row also carries the price of the stocks it names
from 2 minutes before the app recorded it to 30 minutes after, and each source how often its items came before the
move. That is observation too: it reads prices the app already has and feeds nothing.
"""

from __future__ import annotations

import asyncio
import gzip
import http.client
import io
import json
import logging
import re
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .news import (
    ALL_SOURCES,
    FILING,
    HEADLINE,
    MAX_FEED_BYTES,
    SAMPLE,
    SOURCE_GROUPS,
    NewsError,
    NewsItem,
    SourceSpec,
    company_key,
    find_symbols,
    gap_text,
    gdelt_url,
    hms,
    index_weights,
    parse_gdelt,
    parse_nse,
    parse_rss,
    safe_link,
)
from .newsimpact import SESSIONS, impact_of, impact_text, session_of
from .newsprice import NewsPrices
from .newstrack import NewsTracker, track_text
from .timeutil import ist_day, ist_seconds_of_day

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; news-reader/1.0)"
FETCH_TIMEOUT_SEC = 20
DAY_SECONDS = (7 * 3600, 23 * 3600)  # 07:00-23:00 Indian time: each source at its own pace
NIGHT_FACTOR = 5                     # outside it, five times slower (results still come out in the evening)
MAX_BACKOFF_SEC = 900
MAX_ITEMS = 400                      # kept for the screens, newest first
MAX_SEEN = 5000                      # keys remembered, so an item still in a feed is never recorded twice
SHOWN = 150                          # rows sent to a screen
KEEP_DAYS = 7                        # day files kept on disk
LOAD_DAYS = 3                        # days read back at start: older items have left every feed
PAUSE_READS = 2                      # a read more than two intervals (+1 min) after the last good one resumes
PAUSE_GRACE_SEC = 60                 # reading after a break: what came out meanwhile is backlog
TICK_SEC = 1.0
PRICE_CHECK_SEC = 15                 # how often the price record looks for windows that have closed
COVER_FILE = "coverage.json"         # each source's unbroken record (from, last good read), kept across restarts
COVER_SAVE_SEC = 60                  # how often it is written
_DAY_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.jsonl$")
_HTTP_WORDS = {403: "refused the request", 404: "has no such feed", 429: "asked for fewer requests"}
_VALIDATOR = re.compile(r"^[\x20-\x7e]{1,200}$")  # a header value sent back must be plain, short text


def _validator(value: str | None) -> str:
    return value if value and _VALIDATOR.match(value) else ""


def fetch(url: str, validators: dict[str, str] | None = None, timeout: float = FETCH_TIMEOUT_SEC) -> bytes | None:
    """One GET with no retry, because the desk paces the next try. It accepts gzip and caps the size.

    ``validators`` holds the feed's last ETag and Last-Modified: they are sent back, so a feed that has not
    changed answers 304 with no body (``None`` here), and they are updated from each full reply."""
    host = urllib.parse.urlsplit(url).netloc
    headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip",
               "Accept": "application/rss+xml, application/xml, application/json, text/xml;q=0.9, */*;q=0.5"}
    if validators:
        if validators.get("etag"):
            headers["If-None-Match"] = validators["etag"]
        if validators.get("last_modified"):
            headers["If-Modified-Since"] = validators["last_modified"]
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as resp:
            raw = resp.read(MAX_FEED_BYTES + 1)
            zipped = resp.headers.get("Content-Encoding", "").lower() == "gzip"
            if validators is not None:
                validators["etag"] = _validator(resp.headers.get("ETag"))
                validators["last_modified"] = _validator(resp.headers.get("Last-Modified"))
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return None  # unchanged since the last read
        raise NewsError(f"{host} {_HTTP_WORDS.get(exc.code, 'answered')} (HTTP {exc.code})") from exc
    except urllib.error.URLError as exc:
        raise NewsError(f"cannot reach {host}: {exc.reason}") from exc
    except (TimeoutError, OSError, http.client.HTTPException) as exc:
        raise NewsError(f"{host} did not answer ({type(exc).__name__})") from exc
    if zipped:
        try:
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read(MAX_FEED_BYTES + 1)
        except (OSError, EOFError) as exc:
            raise NewsError(f"{host} sent a broken reply") from exc
    if len(raw) > MAX_FEED_BYTES:
        raise NewsError(f"{host} sent more than a feed's worth of data")
    return raw


def read_interval(spec: SourceSpec, now: int) -> int:
    daytime = DAY_SECONDS[0] <= ist_seconds_of_day(now) < DAY_SECONDS[1]
    if spec.parser == "sample" or not spec.slow_at_night or daytime:
        return spec.poll_sec
    return spec.poll_sec * NIGHT_FACTOR


def pause_limit(spec: SourceSpec, last_ok: int) -> int:
    """Seconds after a good read beyond which the next one counts as resuming after a break."""
    return PAUSE_READS * read_interval(spec, last_ok) + PAUSE_GRACE_SEC


def _sort_time(item: NewsItem) -> int:
    """Fresh items in the order they arrived; backlog in the order the sources published it."""
    return item.published if item.backlog and item.published is not None else item.recorded


def _day_file(day: int) -> str:
    return (date(1970, 1, 1) + timedelta(days=day)).isoformat() + ".jsonl"


# ----- the record ----------------------------------------------------------------------------------------
class NewsBook:
    """Every item recorded, newest first. Each Indian day goes to a file, one JSON line per item."""

    def __init__(self, folder: Path | None, started: int) -> None:
        self.folder = folder
        self.started = started
        self.items: dict[str, NewsItem] = {}
        self.seen: dict[str, None] = {}  # insertion-ordered set of keys, kept longer than the items
        self.names: dict[str, str] = {}  # NSE company -> symbol, learnt from filings whose file name names it
        self.loaded = folder is None
        self._day_cache: dict[int, tuple[int, list[NewsItem]]] = {}  # day -> (file size, its items)

    def load(self, now: int) -> None:
        """The last few days' items, with the times they were first recorded."""
        if self.loaded or self.folder is None:
            return
        self.loaded = True
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            _prune(self.folder, ist_day(now))
            for day in range(ist_day(now) - LOAD_DAYS + 1, ist_day(now) + 1):
                for item in _read_day(self.folder / _day_file(day)):
                    self._keep(item)
        except OSError:
            log.exception("news: could not read the saved items")
        self._trim()

    def record(self, found: Iterable[NewsItem], now: int, reading_since: int,
               watch: Sequence[str] = ()) -> list[NewsItem]:
        """Keep what is new, stamped ``now``; return it. An item seen before keeps its first time.

        ``reading_since``: when the app began reading this source without a break. What came out before it is
        backlog; an item with no time of its own is backlog only on the read that began the stretch."""
        found = list(found)
        for item in found:  # learn every company's symbol first: a filing can be listed before its PDF
            if item.kind == FILING and item.symbols:
                self.names.setdefault(company_key(item.title), item.symbols[0])
        new: list[NewsItem] = []
        for item in found:
            if item.key in self.seen:
                continue
            backlog = item.published < reading_since if item.published is not None else reading_since == now
            kept = replace(item, symbols=self._symbols(item, watch), recorded=now, backlog=backlog)
            self._keep(kept)
            new.append(kept)
        self._trim()
        if new:
            self._append(new, now)
        return new

    def rows(self) -> list[NewsItem]:
        return sorted(self.items.values(), key=_sort_time, reverse=True)

    def window(self, start: int, end: int, now: int) -> list[NewsItem]:
        """Every item whose own time (or, without one, its arrival) is in [start, end), oldest first. Read from the
        day files when the book keeps them, so the screens' cut (``MAX_ITEMS``) hides none of a busy evening."""
        pool = list(self.items.values())
        if self.folder is not None:
            for day in range(ist_day(start), ist_day(now) + 1):  # an item is filed under the day it arrived
                pool.extend(self._day_items(day))
        found: dict[str, NewsItem] = {}
        for item in pool:
            at = item.published if item.published is not None else item.recorded
            if start <= at < end:
                found.setdefault(item.key, item)
        return sorted(found.values(), key=lambda i: (i.published if i.published is not None else i.recorded))

    def saved(self, now: int, days: int = KEEP_DAYS) -> Iterator[NewsItem]:
        """Every item saved in the last ``days`` Indian days, today's included, in the order it arrived, each once
        (an item recorded again after a restart keeps its first arrival). Read from the day files a day at a time,
        not cached: the screens' cut (``MAX_ITEMS``) leaves none out, and a week's items are not all held at once."""
        if self.folder is None:
            return
        seen: set[str] = set()
        for day in range(ist_day(now) - days + 1, ist_day(now) + 1):
            for item in sorted(_read_day(self.folder / _day_file(day)), key=lambda i: i.recorded):
                if item.key not in seen:
                    seen.add(item.key)
                    yield item

    def _day_items(self, day: int) -> list[NewsItem]:
        assert self.folder is not None
        path = self.folder / _day_file(day)
        try:
            size = path.stat().st_size
        except OSError:
            return []
        cached = self._day_cache.get(day)
        if cached is None or cached[0] != size:
            cached = (size, _read_day(path))
            self._day_cache[day] = cached
        return cached[1]

    def stats(self, now: int) -> dict[str, dict[str, int | None]]:
        """Per source, today's typical (median) gap over items that arrived while the app ran."""
        today = ist_day(now)
        gaps: dict[str, list[int]] = {}
        for item in self.items.values():
            if not item.backlog and item.gap is not None and ist_day(item.recorded) == today:
                gaps.setdefault(item.source, []).append(item.gap)
        return {src: {"median_gap": int(statistics.median(g)), "gap_n": len(g)} for src, g in gaps.items()}

    def _symbols(self, item: NewsItem, watch: Sequence[str]) -> tuple[str, ...]:
        if item.symbols:
            if item.kind == FILING:
                self.names[company_key(item.title)] = item.symbols[0]
            return item.symbols
        if item.kind == FILING and company_key(item.title) in self.names:
            return (self.names[company_key(item.title)],)
        return find_symbols(item.title, watch)

    def _keep(self, item: NewsItem) -> None:
        self.items[item.key] = item
        self.seen[item.key] = None
        if item.kind == FILING and item.symbols:
            self.names.setdefault(company_key(item.title), item.symbols[0])

    def _trim(self) -> None:
        if len(self.items) > MAX_ITEMS:
            for item in self.rows()[MAX_ITEMS:]:
                del self.items[item.key]
        while len(self.seen) > MAX_SEEN:
            self.seen.pop(next(iter(self.seen)))

    def _append(self, new: list[NewsItem], now: int) -> None:
        if self.folder is None:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with open(self.folder / _day_file(ist_day(now)), "a", encoding="utf-8") as fh:
                for item in new:
                    fh.write(json.dumps(asdict(item), ensure_ascii=False) + "\n")
        except OSError:
            log.exception("news: could not save new items")


def _read_day(path: Path) -> list[NewsItem]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        item = _item_from(line)
        if item is not None:
            out.append(item)
    return out


def _item_from(line: str) -> NewsItem | None:
    """One saved line back to an item; anything malformed is skipped, never trusted."""
    try:
        d = json.loads(line)
        if not isinstance(d, dict) or d.get("source") not in ALL_SOURCES or d.get("kind") not in (FILING, HEADLINE):
            return None
        opt = {k: (int(d[k]) if d.get(k) is not None else None) for k in ("published", "filed")}
        symbols = tuple(str(s)[:24] for s in d.get("symbols", [])[:8])
        return NewsItem(str(d["key"]), d["source"], d["kind"], str(d["title"])[:300], str(d.get("text", ""))[:300],
                        safe_link(d.get("link")), opt["published"], opt["filed"], symbols, int(d["recorded"]),
                        bool(d.get("backlog")))
    except (ValueError, TypeError, KeyError):
        return None


def _prune(folder: Path, today: int) -> None:
    oldest = date(1970, 1, 1) + timedelta(days=today - KEEP_DAYS + 1)
    for path in folder.iterdir():
        m = _DAY_FILE.match(path.name)
        if m and date.fromisoformat(m[1]) < oldest:
            path.unlink(missing_ok=True)


# ----- reading the sources -----------------------------------------------------------------------------
@dataclass
class SourceState:
    spec: SourceSpec
    next_at: float = 0.0
    failures: int = 0
    reads: int = 0
    last_try: int | None = None
    last_ok: int | None = None
    error: str | None = None
    listed: int = 0  # items in the last good read
    reading_since: int | None = None  # the start of the current unbroken stretch of good reads
    covered_from: int | None = None  # every item the source listed from then on is in the record (see _chain)
    validators: dict[str, str] = field(default_factory=dict)  # the feed's ETag and Last-Modified, sent back


class NewsDesk:
    """Reads each source when it is due, one at a time (GDELT asks for one request per 5 seconds)."""

    def __init__(self, book: NewsBook, specs: Sequence[SourceSpec], mode: str, *,
                 get: Callable[[str, dict[str, str]], bytes | None] = fetch, clock: Callable[[], float] = time.time,
                 watch: Callable[[], Sequence[str]] = tuple, kept: dict[str, SourceState] | None = None,
                 prices: NewsPrices | None = None, tracker: NewsTracker | None = None) -> None:
        self.book = book
        self.mode = mode  # "live" or "sample"
        # ``kept`` carries each source's state across a restart (a Settings save restarts the controller): a read
        # that resumes within the break rule keeps its stretch, so items listed during the restart keep their gap.
        kept = {} if kept is None else kept
        self.states = [kept.setdefault(spec.key, SourceState(spec)) for spec in specs]
        self.get = get
        self.clock = clock
        self.watch = watch
        self.prices = prices  # the price around each item (live only); None leaves the rows without it
        self.tracker = tracker  # the live tracker: the price before each item's news, and since; None: clock only
        self._saved_cover: dict[str, tuple[int, int]] = {}  # the last run's record per source: (from, last good read)
        self._cover_saved = 0

    async def run(self, push: Callable[[dict[str, Any]], None]) -> None:
        if not self.book.loaded:
            await asyncio.to_thread(self.book.load, int(self.clock()))
            await asyncio.to_thread(self.load_cover)
        if self.prices is not None and not self.prices.loaded:
            await asyncio.to_thread(self.prices.load, int(self.clock()))
        checked = 0.0
        while True:
            for state in self.states:
                if self.clock() >= state.next_at:
                    push(await self.read(state))
            if self.clock() - checked >= PRICE_CHECK_SEC:
                checked = self.clock()
                self.track(int(checked))
                msg = self.check_prices(int(checked))
                if msg is not None:
                    push(msg)
            await asyncio.sleep(TICK_SEC)

    def track(self, now: int) -> None:
        """The tracker's pass over the list: prices before each item's news, the path minutes, and forgetting
        items that left the list."""
        if self.tracker is None:
            return
        rows = self.book.rows()
        self.tracker.capture(rows, now)
        self.tracker.prune(i.key for i in rows)

    def check_prices(self, now: int) -> dict[str, Any] | None:
        """Checks the windows that have closed; the rows they change, to update in place on the screens."""
        if self.prices is None:
            return None
        keys = self.prices.check(self.book.rows(), now)
        rows = [self.book.items[k] for k in keys if k in self.book.items]
        return {**self.update(rows), "refresh": True} if rows else None

    async def read(self, state: SourceState) -> dict[str, Any]:
        state.last_try = int(self.clock())
        try:
            found, now = await asyncio.to_thread(self._fetch_parse, state)
        except asyncio.CancelledError:
            raise
        except NewsError as exc:
            return self._failed(state, str(exc))
        except Exception as exc:  # a source is an add-on: it never stops the app
            log.exception("news: reading %s failed", state.spec.key)
            return self._failed(state, f"could not read it ({type(exc).__name__})")
        if state.last_ok is None or state.reading_since is None or now - state.last_ok > pause_limit(state.spec,
                                                                                                    state.last_ok):
            state.reading_since = now  # the first good read, or the first after a break
            state.covered_from = self._chain(state, found, now)
        state.reads += 1
        state.failures, state.error, state.last_ok = 0, None, now
        state.next_at = now + read_interval(state.spec, now)
        self._save_cover(now)
        if found is None:  # unchanged since the last read (HTTP 304)
            return self.update([])
        state.listed = len(found)
        new = self.book.record(found, now, state.reading_since, watch=self.watch())
        return self.update(new)

    def _fetch_parse(self, state: SourceState) -> tuple[list[NewsItem] | None, int]:
        """Runs in a worker thread: the reply's arrival is stamped here, before the app does anything else."""
        spec = state.spec
        if spec.parser == "sample":
            now = int(self.clock())
            return sample_items(state.reads + 1, now, state.reading_since), now
        raw = self.get(gdelt_url() if spec.parser == "gdelt" else spec.url, state.validators)
        now = int(self.clock())  # the moment the reply was in: this is when the app recorded it
        if raw is None:
            return None, now
        if spec.parser == "gdelt":
            return parse_gdelt(raw), now
        return (parse_nse(raw) if spec.parser == "nse" else parse_rss(raw, spec.key)), now

    def _chain(self, state: SourceState, found: list[NewsItem] | None, now: int) -> int:
        """Where the source's record turns complete, at the first read of a stretch: a feed lists its latest items, so
        everything from the oldest one listed is in hand. When that reaches back to the last good read before (in this
        run, or the run before), the record is unbroken from where that one's began."""
        if found is None:  # unchanged since the last read: nothing came out in between
            floor = state.last_ok if state.last_ok is not None else now
        else:
            floor = min((i.published for i in found if i.published is not None), default=now)
        before = ((state.covered_from, state.last_ok) if state.covered_from is not None and state.last_ok is not None
                  else self._saved_cover.get(state.spec.key))
        return before[0] if before is not None and floor <= before[1] else floor

    def load_cover(self) -> None:
        """The last run's record per source, if this one starts before a new read could chain on to it."""
        if self.book.folder is None:
            return
        try:
            raw = json.loads((self.book.folder / COVER_FILE).read_text(encoding="utf-8"))
            self._saved_cover = {str(k): (int(v[0]), int(v[1])) for k, v in raw.items()}
        except (OSError, ValueError, TypeError, IndexError, AttributeError):
            self._saved_cover = {}

    def _save_cover(self, now: int) -> None:
        if self.book.folder is None or now - self._cover_saved < COVER_SAVE_SEC:
            return
        self._cover_saved = now
        data = {s.spec.key: [s.covered_from, s.last_ok] for s in self.states
                if s.covered_from is not None and s.last_ok is not None}
        try:
            self.book.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.book.folder / (COVER_FILE + ".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(self.book.folder / COVER_FILE)
        except OSError:
            log.exception("news: could not save the record's coverage")

    def coverage(self, key: str) -> tuple[int, int] | None:
        """(from, to): the source's record is complete over that span, to its last good read. None before one."""
        for state in self.states:
            if state.spec.key == key and state.covered_from is not None and state.last_ok is not None:
                return state.covered_from, state.last_ok
        return None

    def _failed(self, state: SourceState, error: str) -> dict[str, Any]:
        now = int(self.clock())
        state.failures += 1
        state.error = error[:200]
        state.next_at = now + min(read_interval(state.spec, now) * 2 ** state.failures, MAX_BACKOFF_SEC)
        log.warning("news: %s: %s", state.spec.key, state.error)
        return self.update([])

    def sources(self, now: int) -> list[dict[str, Any]]:
        stats = self.book.stats(now)
        price = self.prices.summary() if self.prices is not None else {}
        return [{"key": s.spec.key, "name": s.spec.name, "kind": s.spec.kind, "time_label": s.spec.time_label,
                 "state": "error" if s.error else ("ok" if s.last_ok else "waiting"), "error": s.error,
                 "last_ok": s.last_ok, "last_try": s.last_try, "next_at": int(s.next_at) if s.next_at else None,
                 "every_sec": read_interval(s.spec, now), "listed": s.listed, "reading_since": s.reading_since,
                 "price": price.get(s.spec.key) if self.prices is not None else None,
                 "group": s.spec.group, "group_name": SOURCE_GROUPS.get(s.spec.group, s.spec.group),
                 **stats.get(s.spec.key, {"median_gap": None, "gap_n": 0})} for s in self.states]

    def update(self, new: list[NewsItem]) -> dict[str, Any]:
        """What a read pushes to the screens: the new items and every source's state."""
        now = int(self.clock())
        watch = set(self.watch())
        if self.tracker is not None:
            self.tracker.capture(new, now)
        return {"type": "news", "partial": True, "mode": self.mode, "now": now, "started": self.book.started,
                "prices": self.prices is not None, "sources": self.sources(now),
                "items": [item_row(i, watch, self.prices.for_item(i, now) if self.prices else None, now=now,
                                   tracker=self.tracker) for i in new]}

    def track_message(self, keys: Collection[str] | None = None) -> dict[str, Any]:
        """Each listed item's tracker, for a screen that refreshes them every few seconds: only rows with a price,
        and of those only ``keys`` when a screen names them (the rows it shows), as the price paths are heavy."""
        now = int(self.clock())
        want = None if keys is None else set(keys)
        out: dict[str, Any] = {}
        if self.tracker is not None:
            for item in self.book.rows()[:SHOWN]:
                if want is not None and item.key not in want:
                    continue
                track = self.tracker.track(item, now)
                if track["stocks"] or track["moves"]:
                    out[item.key] = track
        state = self.tracker.feed_state(now) if self.tracker is not None else {"feed": "none", "opens": None}
        return {"type": "news_track", "mode": self.mode, "now": now, **state, "items": out}

    def message(self) -> dict[str, Any]:
        """The whole list, for a screen that opens the tab."""
        msg = self.update(self.book.rows()[:SHOWN])
        return {**msg, "partial": False}


def off_message(now: int, note: str = "News is off. Turn it on in Settings, Events (news).") -> dict[str, Any]:
    return {"type": "news", "partial": False, "mode": "off", "now": now, "started": now, "sources": [], "items": [],
            "note": note}


def item_row(item: NewsItem, watch: set[str], price: list[dict[str, Any]] | None = None, *, now: int | None = None,
             tracker: NewsTracker | None = None) -> dict[str, Any]:
    """One row for the screens. ``price``: each tag's price check (``NewsPrices.for_item``), if there is a record.
    ``impact``: the sectors and stocks it may move, and why (``obscan.newsimpact``); ``track``: the live tracker
    (``obscan.newstrack``) without its price paths, which ``NewsDesk.track_message`` sends for the rows on a screen;
    ``moves``: each priced stock's move today and since the news."""
    spec = ALL_SOURCES.get(item.source)
    impact = impact_of(item)
    linked = sorted(watch & set(impact.symbols()) - set(item.symbols))
    session = session_of(item.published if item.published is not None else item.recorded)
    track = tracker.track(item, now, paths=False) if tracker is not None and now is not None else None
    moves = track.pop("moves") if track is not None else {}
    return {"key": item.key, "source": item.source, "source_name": spec.name if spec else item.source,
            "group": spec.group if spec else "markets",
            "kind": item.kind, "title": item.title, "text": item.text, "link": item.link,
            "published": item.published, "filed": item.filed, "recorded": item.recorded, "gap": item.gap,
            "backlog": item.backlog, "time_label": spec.time_label if spec else "Source time",
            "symbols": list(item.symbols), "mine": bool(watch & set(item.symbols)), "linked_mine": linked,
            "watched": sorted(watch & (set(item.symbols) | set(impact.symbols()))),
            "weights": index_weights(item.symbols), "price": price or [],
            "session": session, "session_label": SESSIONS.get(session or "", ""),
            "impact": impact.row(), "moves": moves, "track": track}


# ----- practice samples (no network): made up, labelled as such on every row ----------------------------
SAMPLE_ROWS: tuple[tuple[str, str, str, tuple[str, ...], int], ...] = (
    (FILING, "Practice sample: Reliance Industries Limited", "Trading window closure (made-up example)",
     ("RELIANCE",), 6),
    (HEADLINE, "Practice sample: each row shows the source's time, when the app recorded it and the gap", "", (), 41),
    (FILING, "Practice sample: HDFC Bank Limited", "Copy of newspaper publication (made-up example)",
     ("HDFCBANK",), 12),
    (HEADLINE, "Practice sample: a headline that names a watched stock, such as Infosys, gets its tag", "", (), 75),
    (HEADLINE, "Practice sample: GDELT's time is when its crawler saw a story, in 15-minute batches", "", (), 300),
    (FILING, "Practice sample: ICICI Bank Limited", "Compliance certificate (made-up example)", ("ICICIBANK",), 9),
    (HEADLINE, "Practice sample: crude oil falls 3% as supply fears ease (made-up example)", "", (), 95),
    (HEADLINE, "Practice sample: RBI cuts repo rate by 25 basis points (made-up example)", "", (), 60),
    (HEADLINE, "Practice sample: rupee falls to a record low against the dollar (made-up example)", "", (), 120),
)
_FIRST_READ = ((0, 3 * 3600), (6, 25 * 60), (1, 90))  # row, age in seconds: already out when practice starts


def sample_items(read_no: int, now: int, reading_since: int | None = None) -> list[NewsItem]:
    """Made-up rows for practice and tests: three already out at the first read, then one new row per read
    (never older than the reading, so only the first three are backlog)."""
    picks = _FIRST_READ if read_no == 1 else (((read_no + 1) % len(SAMPLE_ROWS), -1),)
    out = []
    for row, age in picks:
        kind, title, text, symbols, lag = SAMPLE_ROWS[row]
        published = now - age if age >= 0 else max(now - lag, reading_since if reading_since is not None else now)
        out.append(NewsItem(f"sample:{read_no}:{row}", SAMPLE.key, kind, title, text, "", published,
                            published - 25 if kind == FILING else None, symbols))
    return out


def _stories(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same story from several sources once, from the source that had it first; filings stay one each."""
    first: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = r["key"] if r["kind"] == FILING else " ".join(re.findall(r"[a-z0-9]+", r["title"].lower()))
        if key not in first or r["recorded"] < first[key]["recorded"]:
            first[key] = r
    keep = {id(r) for r in first.values()}
    return [r for r in rows if id(r) in keep]


def news_text(msg: dict[str, Any], symbol: str | None = None, limit: int = 10) -> str:
    """The latest items for Telegram ``/news [SYMBOL]``."""
    if msg.get("mode") == "off":
        return msg.get("note") or "News is off. Turn it on in Settings, Events (news)."
    rows = [r for r in _stories(msg.get("items", [])) if symbol is None or symbol in r["symbols"]
            or any(symbol in x["symbols"] for x in (r.get("impact") or {}).get("links", []))][:limit]
    head = (f"Events{' for ' + symbol if symbol else ''}, newest first. Indian time; gap = when the app got it "
            "minus the source's own time.")
    if not rows:
        return head + "\n\nNothing yet."
    lines = [head, ""]
    for r in rows:
        tags = f" [{', '.join(r['symbols'][:3])}]" if r["symbols"] else ""
        subject = f": {r['text']}" if r["kind"] == FILING and r["text"] else ""
        late = " (already out when the app began reading)" if r["backlog"] else ""
        when = SESSIONS.get(r.get("session") or "", "")
        session = f" ({when.lower()})" if when else ""
        lines.append(f"{hms(r['published'])} {r['source_name']}{tags} - {r['title']}{subject}\n"
                     f"   got {hms(r['recorded'])}, gap {gap_text(r['gap'])}{late}{session}")
        impact = impact_text(r.get("impact") or {})
        if impact:
            lines.append(f"   may move: {impact} (textbook links, not tested)")
        live = track_text(r.get("track"), int(msg.get("now") or 0)) if msg.get("now") else ""
        if live:
            lines.append(f"   live: {live}")
        lines.extend(f"   price {price_text(p)}" for p in r.get("price", [])[:2])
    return "\n".join([*lines, *price_summary_lines(msg.get("sources", [])), "",
                      "Shown as it arrives. It changes no alert, grade or plan."])


def _pct(bps: float | None) -> str:
    return "?" if bps is None else f"{bps / 100:+.2f}%"


def price_text(p: dict[str, Any]) -> str:
    """One tag's price check, in words: 'INFY -0.05% in the 2 min before, +0.62% in the 30 min after (came first)'."""
    sym, status = p.get("symbol", ""), p.get("status")
    if status == "ok":
        first = " (came first)" if p.get("first") else ""
        return f"{sym} {_pct(p.get('before'))} in the 2 min before, {_pct(p.get('after'))} in the 30 min after{first}"
    return {"waiting": f"{sym}: checked at {hms(p.get('due'))}", "closed": f"{sym}: market closed, not checked",
            "off feed": f"{sym}: not on the price feed", "no price": f"{sym}: no fresh price then",
            "missed": f"{sym}: not checked (the app was not running)"}.get(status, f"{sym}: {status}")


def price_summary_lines(sources: Iterable[dict[str, Any]]) -> list[str]:
    """Per source, over the kept week: did its items come before the price moved?"""
    rows = [s for s in sources if s.get("price") and s["price"].get("checked")]
    if not rows:
        return []
    out = ["", "Before the move? Price of the named stock or index, 2 min before to 30 min after (last 7 days):"]
    for s in rows:
        p = s["price"]
        out.append(f"{s['name']}: {p['checked']} checked, {p['moved']} moved 0.2% or more, {p['first']} came "
                   f"first, {p['beat']} left enough after costs from minute 2 (had you picked the direction)")
    return out
