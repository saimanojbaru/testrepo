"""Did the news reach the phone before the price moved? For each new item that names a stock or an index, the
price from 2 minutes before the app recorded it to 30 minutes after, and per source how often the item came first
and how much was left after costs.

Observation only: it reads prices the app already has and changes no alert, tier, grade, plan, cost or the
forward test (``tests/test_news.py`` checks that no engine module imports it).

t0 is when the app recorded the item (this device's clock). Each price is the last tick the app saw in that
minute (``PriceBook.at``; the broker feeds send ticks), so a move in the same minute as the item counts as before
it: the check can only understate how often the news came first. Only instruments on the app's price feed are
checked: the watchlist and, with the index-members setting on (the default), the members of the indices on it.
"""

from __future__ import annotations

import json
import logging
import statistics
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol

from .config import NSE_CLOSE_MIN, NSE_OPEN_MIN
from .costs import TYPICAL_SPREAD_BPS, charges
from .drivers import basket
from .indices import BY_SYMBOL
from .news import ALL_SOURCES, SAMPLE, NewsItem
from .timeutil import ist_day, ist_seconds_of_day

log = logging.getLogger(__name__)

OFFSETS = (-120, 0, 120, 300, 600, 1800)  # seconds from t0: the prices kept for each check
BEFORE, AT, AFTER_2, AFTER_30 = 0, 1, 2, 5  # their places in OFFSETS
SETTLE_SEC = 75              # the minute at t0 + 30 min has closed and reached the app
LATE_SEC = 55 * 60           # past this the price record (an hour per instrument) no longer reaches t0 - 2 min
MOVE_BPS = 20.0              # a move from 2 min before to 30 min after this big or bigger counts as a move
MAX_SYMBOLS = 3              # tags checked per item
SLIP_NIFTY50_BPS = 3.0       # slippage a side: Nifty 50 stocks, other stocks, index futures
SLIP_OTHER_BPS = 5.0
SLIP_INDEX_BPS = TYPICAL_SPREAD_BPS
KEEP_DAYS = 7
OK, CLOSED, NO_PRICE, OFF_FEED, WAITING, MISSED = "ok", "closed", "no price", "off feed", "waiting", "missed"
SAVED = (OK, CLOSED, NO_PRICE, OFF_FEED)


class Prices(Protocol):
    def at(self, symbol: str, ts: int) -> float | None: ...
    def has(self, symbol: str) -> bool: ...


@dataclass(frozen=True)
class PriceCheck:
    key: str                              # the news item's key
    source: str
    symbol: str
    t0: int                               # when the app recorded the item, UTC epoch seconds
    status: str                           # one of SAVED
    prices: tuple[float, ...] = ()        # at OFFSETS, when OK
    cost_bps: float = 0.0                 # a round trip at the trade value, with slippage

    def _bps(self, a: int, b: int) -> float | None:
        if self.status != OK or len(self.prices) != len(OFFSETS) or self.prices[a] <= 0:
            return None
        return (self.prices[b] / self.prices[a] - 1) * 1e4

    @property
    def before_bps(self) -> float | None:
        """From 2 minutes before the item to when the app recorded it."""
        return self._bps(BEFORE, AT)

    @property
    def after_bps(self) -> float | None:
        """From when the app recorded the item to 30 minutes later."""
        return self._bps(AT, AFTER_30)

    @property
    def left_bps(self) -> float | None:
        """From 2 minutes after the item (a fast human trade) to 30 minutes after."""
        return self._bps(AFTER_2, AFTER_30)

    @property
    def total_bps(self) -> float | None:
        return self._bps(BEFORE, AFTER_30)

    @property
    def moved(self) -> bool:
        total = self.total_bps
        return total is not None and abs(total) >= MOVE_BPS

    @property
    def first(self) -> bool:
        """The price moved, and at least half of the move came after the app recorded the item."""
        total, after = self.total_bps, self.after_bps
        return self.moved and after is not None and after * total > 0 and abs(after) >= abs(total) / 2

    @property
    def beat_cost(self) -> bool:
        """What was left from minute 2 to minute 30 paid a round trip, had the direction been picked right."""
        left = self.left_bps
        return left is not None and abs(left) > self.cost_bps

    def row(self) -> dict[str, Any]:
        def r(x: float | None) -> float | None:
            return None if x is None else round(x, 1)
        return {"symbol": self.symbol, "status": self.status, "before": r(self.before_bps), "after": r(self.after_bps),
                "left": r(self.left_bps), "cost": round(self.cost_bps, 1), "moved": self.moved, "first": self.first,
                "beat": self.beat_cost}


def in_market(t0: int) -> bool:
    """The whole window, 2 minutes before to 30 minutes after, inside a weekday session (holidays are caught by
    the price record, which has nothing fresh then)."""
    start, end = t0 + OFFSETS[0], t0 + OFFSETS[-1]
    if ist_day(start) != ist_day(end) or (ist_day(start) + 3) % 7 >= 5:  # 1 Jan 1970 was a Thursday
        return False
    return ist_seconds_of_day(start) >= NSE_OPEN_MIN * 60 and ist_seconds_of_day(end) <= NSE_CLOSE_MIN * 60


def cost_bps(symbol: str, trade_value: float) -> float:
    """A round trip at ``trade_value`` rupees: index futures for an index, the stock itself for a stock."""
    value = max(trade_value, 1.0)
    if symbol in BY_SYMBOL:
        return charges("futures", value, value) / value * 1e4 + 2 * SLIP_INDEX_BPS
    nifty = basket("NIFTY")
    slip = SLIP_NIFTY50_BPS if nifty is not None and symbol in {m.symbol for m in nifty.members} else SLIP_OTHER_BPS
    return charges("cash", value, value) / value * 1e4 + 2 * slip


def checkable(item: NewsItem) -> bool:
    return not item.backlog and bool(item.symbols) and item.source != SAMPLE.key


class NewsPrices:
    """The price around each new item, kept for a week. Each Indian day goes to a file, one JSON line per check."""

    def __init__(self, folder: Path | None, prices: Callable[[], Prices | None],
                 trade_value: Callable[[], float] = lambda: 500_000.0) -> None:
        self.folder = folder
        self.prices = prices
        self.trade_value = trade_value
        self.checks: dict[tuple[str, str], PriceCheck] = {}
        self.loaded = folder is None

    def load(self, now: int) -> None:
        if self.loaded or self.folder is None:
            return
        self.loaded = True
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            oldest = ist_day(now) - KEEP_DAYS + 1
            for path in sorted(self.folder.glob("*.jsonl")):
                try:
                    day = (date.fromisoformat(path.stem) - date(1970, 1, 1)).days
                except ValueError:
                    continue
                if day < oldest:
                    path.unlink(missing_ok=True)
                    continue
                for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                    check = _check_from(line)
                    if check is not None:
                        self.checks[(check.key, check.symbol)] = check
        except OSError:
            log.exception("news prices: could not read the saved checks")

    def check(self, items: Iterable[NewsItem], now: int) -> list[str]:
        """Checks every item whose window has closed (or that came with the market shut); returns their keys."""
        made: list[PriceCheck] = []
        book = self.prices()
        for item in items:
            if not checkable(item) or now > item.recorded + LATE_SEC:
                continue
            market = in_market(item.recorded)
            if market and (book is None or now < item.recorded + OFFSETS[-1] + SETTLE_SEC):
                continue
            for symbol in item.symbols[:MAX_SYMBOLS]:
                if (item.key, symbol) in self.checks:
                    continue
                check = self._measure(item, symbol, book) if market and book is not None else \
                    PriceCheck(item.key, item.source, symbol, item.recorded, CLOSED)
                self.checks[(item.key, symbol)] = check
                made.append(check)
        self._save(made, now)
        return list(dict.fromkeys(c.key for c in made))

    def _measure(self, item: NewsItem, symbol: str, book: Prices) -> PriceCheck:
        if not book.has(symbol):
            return PriceCheck(item.key, item.source, symbol, item.recorded, OFF_FEED)
        prices = [book.at(symbol, item.recorded + off) for off in OFFSETS]
        if any(p is None or p <= 0 for p in prices):  # a gap in the feed, or a holiday
            return PriceCheck(item.key, item.source, symbol, item.recorded, NO_PRICE)
        return PriceCheck(item.key, item.source, symbol, item.recorded, OK, tuple(float(p) for p in prices),
                          cost_bps(symbol, self.trade_value()))

    def for_item(self, item: NewsItem, now: int) -> list[dict[str, Any]]:
        """Each checked tag's numbers, or why it has none: waiting (with the time it is due), market closed, not on
        the price feed, no fresh price (a gap or a holiday), or missed (the app was not running through it)."""
        if not checkable(item):
            return []
        out = []
        due = item.recorded + OFFSETS[-1] + SETTLE_SEC
        for symbol in item.symbols[:MAX_SYMBOLS]:
            check = self.checks.get((item.key, symbol))
            if check is not None:
                out.append(check.row())
            elif not in_market(item.recorded):
                out.append({"symbol": symbol, "status": CLOSED})
            elif now < due:
                out.append({"symbol": symbol, "status": WAITING, "due": due})
            else:
                out.append({"symbol": symbol, "status": MISSED})
        return out

    def summary(self) -> dict[str, dict[str, Any]]:
        """Per source over the kept week: how many tags were checked, moved, came first, and paid the costs."""
        rows: dict[str, list[PriceCheck]] = {}
        for check in self.checks.values():
            rows.setdefault(check.source, []).append(check)
        out = {}
        for source, checks in rows.items():
            ok = [c for c in checks if c.status == OK]
            left_net = [abs(c.left_bps or 0.0) - c.cost_bps for c in ok]
            out[source] = {
                "checked": len(ok), "moved": sum(c.moved for c in ok), "first": sum(c.first for c in ok),
                "beat": sum(c.beat_cost for c in ok), "closed": sum(c.status == CLOSED for c in checks),
                "no_price": sum(c.status in (NO_PRICE, OFF_FEED) for c in checks),
                "median_left_net": round(statistics.median(left_net), 1) if left_net else None,
                "days": len({ist_day(c.t0) for c in checks}),
            }
        return out

    def saved(self, now: int, days: int = KEEP_DAYS) -> list[PriceCheck]:
        """Every saved check of an item the app recorded in the last ``days`` Indian days, today's included, in the
        order the items came, each item's stock once (a later line replaces an earlier one, as on loading). Read from
        the day files, not from the checks held here, which the engine may be adding to while this runs (the Events
        tab's export)."""
        if self.folder is None:
            return []
        first, last = ist_day(now) - days + 1, ist_day(now)
        found: dict[tuple[str, str], PriceCheck] = {}
        for day in range(first, last + 1):  # a check is filed under the day it was made, never before its item
            path = self.folder / _day_name(day)
            if not path.exists():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:  # one unreadable day leaves the others, and the news export, as they are
                log.exception("news prices: could not read %s", path.name)
                continue
            for line in text.splitlines():
                check = _check_from(line)
                if check is not None and first <= ist_day(check.t0) <= last:
                    found[(check.key, check.symbol)] = check
        return sorted(found.values(), key=lambda c: c.t0)

    def _save(self, made: list[PriceCheck], now: int) -> None:
        if self.folder is None or not made:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with open(self.folder / _day_name(ist_day(now)), "a", encoding="utf-8") as fh:
                for check in made:
                    fh.write(json.dumps(asdict(check)) + "\n")
        except OSError:
            log.exception("news prices: could not save the checks")


def _day_name(day: int) -> str:
    """The file of one Indian day's checks."""
    return (date(1970, 1, 1) + timedelta(days=day)).isoformat() + ".jsonl"


def _check_from(line: str) -> PriceCheck | None:
    """One saved line back to a check; anything malformed is skipped, never trusted."""
    try:
        d = json.loads(line)
        if not isinstance(d, dict) or d.get("source") not in ALL_SOURCES or d.get("status") not in SAVED:
            return None
        prices = tuple(float(p) for p in d.get("prices", ())[:len(OFFSETS)])
        if d["status"] == OK and (len(prices) != len(OFFSETS) or min(prices) <= 0):
            return None
        return PriceCheck(str(d["key"])[:300], d["source"], str(d["symbol"])[:24], int(d["t0"]), d["status"], prices,
                          float(d.get("cost_bps", 0.0)))
    except (ValueError, TypeError, KeyError):
        return None
