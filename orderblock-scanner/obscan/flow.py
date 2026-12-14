"""Where the money is going today, and what it does to each index: the Flow tab.

Description only. Nothing here feeds an alert, a grade, a tier or the forward test (a test runs
the same feed with and without it and checks the alerts are identical), so none of these numbers
is a tested signal.

Per stock, from the same closed 1-minute bars every detector sees:

* traded value today, in rupees crore: the exchange's average traded price times volume when the feed
  sends them, otherwise typical price times volume over today's bars (the VWAP's numerator);
* relative volume: today's volume so far over the median of the last ``BASELINE_DAYS`` sessions'
  volume by the same minute. The warm-up loads about five sessions, so that is the baseline; a
  20-session one would quadruple what the phone downloads at start. The median, not the mean, so
  one results day in the baseline does not hide today;
* distance from VWAP, the VWAP the card shows;
* order-flow delta, an estimate: (buy - sell) / volume today. Live minutes split each feed
  snapshot's volume by the quote rule (at the ask = buy) or the tick rule; minutes from the warm-up
  split by where the bar closed in its range. Neither sees individual trades;
* heavy-minute net, an estimate: buy minus sell traded value in minutes that traded at least
  ``HEAVY_X`` times the stock's usual volume for that part of the day. The broker feeds carry no
  trade sizes, so a "large trade" cannot be picked out; a heavy minute is the nearest thing the
  bars show. Each of the first ``OPEN_EACH_MIN`` minutes is measured against the same minute on
  past days, not against its 15-minute slot: the open always trades several times the rest of its
  slot, and on the slot rule 36% of stock-days were "heavy" at 09:15 (held-out stocks, one year;
  4% with the per-minute rule, against 4 to 7% for later minutes);
* active: relative volume above ``ACTIVE_RVOL`` and |delta| above ``ACTIVE_DELTA``. The thresholds
  came with the design brief, not from data, and the flag was then tested (``scripts/flow_study.py``):
  on 102 held-out stocks over two years, the 30 minutes after it went the delta's way by +0.37 bp
  (SE 0.73) and -0.02 bp (SE 0.68), with a round trip costing several bp. It describes; it does not predict.

Per index, from ``obscan.drivers``: points today and who added them (the top five against the
rest), breadth weighted by traded value, the top three's share, and sector points over the day,
the last hour and the last 15 minutes. Breadth and concentration were tested as predictors of the
next move and failed (README, "Index drivers"): they explain, they do not forecast.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from itertools import accumulate
from statistics import median
from typing import TYPE_CHECKING, Any

from .drivers import FLAT_PCT, HOUR_MIN, RECENT_MIN, PriceBook, basket, compute, day_refs, recent_refs
from .models import Bar
from .priority import OPTION_IV_CEILING
from .sectors import is_index, sector_of
from .timeutil import ist_day, ist_seconds_of_day

if TYPE_CHECKING:
    from .engine import SymbolEngine

BASELINE_DAYS = 5        # past sessions behind relative volume and a stock's usual volume
MIN_BASELINE_DAYS = 3    # fewer than this: no relative volume, no heavy minutes
SLOT_MIN = 15            # usual volume: median 1-minute volume in each 15-minute part of the session
MIN_SLOT_SAMPLES = 10
OPEN_EACH_MIN = 5        # ... except the first minutes, each against the same minute on past days
HEAVY_X = 5.0
ACTIVE_RVOL = 1.5
ACTIVE_DELTA = 0.25
TOP_N = 5
CRORE = 1e7
NOTE = ("Description, not a tested signal: nothing on this tab changes an alert. Delta and heavy minutes are "
        "estimates from 1-minute bars (no trade-by-trade data).")
ACTIVE_TEST = ("Tested, and no edge: on 102 held-out stocks over two years, the 30 minutes after a stock turned active "
               "went the delta's way by +0.37 bp (SE 0.73, 5,188 times) and \u22120.02 bp (SE 0.68, 5,325 times), "
               "before a round trip that costs several bp.")
# Relative volume against the size of the next 30 minutes' move, each stock against its own usual move (the same
# 102 held-out stocks and checkpoints as the active flag; scripts/flow_study.py --size). Size, not direction.
RVOL_SIZE = ((0.8, 1.26, 1.27), (1.5, 1.36, 1.37), (3.0, 1.52, 1.53), (None, 1.84, 1.87))  # (rvol under, yr 1, yr 2)
RVOL_TEST = ("Tested, size not direction: stocks at 3\u00d7 their usual volume or more moved about 1.5 times as far in "
             "the next 30 minutes as stocks under 0.8\u00d7 (1.46 and 1.47 times, 102 held-out stocks, two years, "
             "each against its own usual move). It does not say which way, and an option on a busy stock is "
             "usually priced for it.")


@dataclass(slots=True)
class _Day:
    day: int
    volume: list[float]       # 1-minute volume by minute of the session (0 where no bar came)
    total: float = 0.0
    value: float = 0.0        # typical price x volume, rupees
    buy: float = 0.0
    sell: float = 0.0
    heavy_net: float = 0.0    # buy - sell traded value in heavy minutes, rupees
    heavy_minutes: int = 0
    last: int = -1            # the latest minute of the session with a bar


@dataclass(frozen=True, slots=True)
class _Past:
    cum: tuple[float, ...]    # volume traded by the end of each minute of the session
    volume: tuple[float, ...]


class _StockFlow:
    """One stock's day so far and its last few finished days."""

    def __init__(self, minutes: int) -> None:
        self.minutes = minutes
        self.today: _Day | None = None
        self.past: deque[_Past] = deque(maxlen=BASELINE_DAYS)
        self.usual: list[float | None] = []
        self.last_start = 0

    def add(self, bar: Bar, minute: int, day: int) -> None:
        if bar.start <= self.last_start:
            return  # a minute already counted (the warm-up's last bar and the first live one), or an older one
        self.last_start = bar.start
        if self.today is None or day != self.today.day:
            self._roll(day)
        today = self.today
        assert today is not None
        today.volume[minute] += bar.volume
        today.total += bar.volume
        typical = (bar.high + bar.low + bar.close) / 3
        today.value += typical * bar.volume
        today.buy += bar.buy_volume
        today.sell += bar.sell_volume
        today.last = max(today.last, minute)
        usual = self.usual[minute] if self.usual else None
        if usual and bar.volume >= HEAVY_X * usual:
            today.heavy_net += (bar.buy_volume - bar.sell_volume) * typical
            today.heavy_minutes += 1

    def _roll(self, day: int) -> None:
        if self.today is not None and self.today.total > 0:
            vol = tuple(self.today.volume)
            self.past.append(_Past(tuple(accumulate(vol)), vol))
        self.usual = _usual_volume(self.past, self.minutes) if len(self.past) >= MIN_BASELINE_DAYS else []
        self.today = _Day(day, [0.0] * self.minutes)

    def rvol(self) -> float | None:
        today = self.today
        if today is None or today.last < 0 or len(self.past) < MIN_BASELINE_DAYS:
            return None
        base = median(p.cum[today.last] for p in self.past)
        return today.total / base if base > 0 else None


def _usual_volume(past: Iterable[_Past], minutes: int) -> list[float | None]:
    """Each minute of the session's usual volume over the past days: the median 1-minute volume of its
    ``SLOT_MIN``-minute part of the session, or for the first ``OPEN_EACH_MIN`` minutes, the median of
    that same minute (the open trades far more than the rest of its slot)."""
    days = list(past)
    out: list[float | None] = []
    for start in range(0, minutes, SLOT_MIN):
        sample = [v for p in days for v in p.volume[start:start + SLOT_MIN] if v > 0]
        usual = median(sample) if len(sample) >= MIN_SLOT_SAMPLES else None
        out.extend([usual] * min(SLOT_MIN, minutes - start))
    for minute in range(min(OPEN_EACH_MIN, minutes)):
        sample = [p.volume[minute] for p in days if p.volume[minute] > 0]
        out[minute] = median(sample) if len(sample) >= MIN_BASELINE_DAYS else None
    return out


class FlowBook:
    """Fed with every closed 1-minute bar of the watched stocks (warm-up and live). Reads bars, never
    changes them, and nothing in the alert path reads it."""

    def __init__(self, open_min: int, close_min: int) -> None:
        self.open_min = open_min
        self.minutes = close_min - open_min
        self._stocks: dict[str, _StockFlow] = {}

    def on_bar(self, bar: Bar) -> None:
        if bar.tf != 1 or is_index(bar.symbol):
            return
        minute = (ist_seconds_of_day(bar.start) - self.open_min * 60) // 60
        if not 0 <= minute < self.minutes:
            return
        stock = self._stocks.get(bar.symbol)
        if stock is None:
            stock = self._stocks[bar.symbol] = _StockFlow(self.minutes)
        stock.add(bar, minute, ist_day(bar.start))

    def value(self, symbol: str) -> float | None:
        stock = self._stocks.get(symbol)
        today = stock.today if stock is not None else None
        return today.value if today is not None and today.value > 0 else None

    def stats(self, symbol: str) -> dict[str, Any] | None:
        stock = self._stocks.get(symbol)
        today = stock.today if stock is not None else None
        if stock is None or today is None or today.total <= 0:
            return None
        rvol = stock.rvol()
        delta = (today.buy - today.sell) / today.total
        return {"rvol": None if rvol is None else round(rvol, 2), "baseline_days": len(stock.past),
                "delta": round(delta, 3), "heavy_cr": round(today.heavy_net / CRORE, 2),
                "heavy_minutes": today.heavy_minutes, "minute": today.last}


def traded_value(symbol: str, book: FlowBook, prices: PriceBook) -> float | None:
    """The exchange's figure when the feed sends it, otherwise the bars'."""
    return prices.feed_value(symbol) or book.value(symbol)


def is_active(rvol: float | None, delta: float | None) -> bool:
    return rvol is not None and delta is not None and rvol > ACTIVE_RVOL and abs(delta) > ACTIVE_DELTA


def stock_row(symbol: str, engine: SymbolEngine, book: FlowBook, prices: PriceBook) -> dict[str, Any]:
    price = engine.last_price
    vwap = engine.session.vwap(engine.forming_1m())
    exchange = prices.feed_value(symbol)
    value = exchange or book.value(symbol)
    stats = book.stats(symbol) or {}
    chg = engine.change_pct()
    row = {"symbol": symbol, "sector": sector_of(symbol), "price": price,
           "chg": None if chg is None else round(chg, 2),
           "value_cr": None if value is None else round(value / CRORE, 1),
           "value_source": "exchange" if exchange else "bars",
           "vwap_dist": None if price is None or not vwap else round((price - vwap) / vwap * 100, 2),
           "rvol": stats.get("rvol"), "baseline_days": stats.get("baseline_days", 0),
           "delta": stats.get("delta"), "heavy_cr": stats.get("heavy_cr"),
           "heavy_minutes": stats.get("heavy_minutes", 0)}
    row["active"] = is_active(row["rvol"], row["delta"])
    return row


def stock_rows(engines: Mapping[str, SymbolEngine], book: FlowBook, prices: PriceBook) -> list[dict[str, Any]]:
    """Every watched stock (indices have no volume), biggest traded value first."""
    rows = [stock_row(s, e, book, prices) for s, e in engines.items() if not is_index(s)]
    return sorted(rows, key=lambda r: -(r["value_cr"] or 0))


def _value_breadth(members: Iterable[Any], book: FlowBook, prices: PriceBook) -> tuple[float | None, float]:
    """Share of today's traded value in rising members, and the index weight those members cover."""
    up = total = weight = 0.0
    for c in members:
        value = traded_value(c.symbol, book, prices)
        if not value:
            continue
        total += value
        weight += c.weight
        if c.pct > FLAT_PCT:
            up += value
    return (up / total if total else None), weight


def _sector_rows(day: Any, hour: Any, recent: Any) -> list[dict[str, Any]]:
    by_hour = {s: p for s, p, _ in hour.sectors}
    by_recent = {s: p for s, p, _ in recent.sectors}
    return [{"sector": s, "day": round(p, 2), "hour": round(by_hour.get(s, 0.0), 2),
             "m15": round(by_recent.get(s, 0.0), 2), "n": n} for s, p, n in day.sectors]


def index_flow(prices: PriceBook, book: FlowBook, index: str) -> dict[str, Any] | None:
    """How today's moves in its members add up to the index's move, and who is adding now."""
    b = basket(index)
    if b is None:
        return None
    level, prev = prices.last.get(index), prices.prev.get(index)
    actual = level - prev if level is not None and prev else None
    now = prices.now_minute
    day = compute(b, day_refs(prices, b), "day", actual)
    hour = compute(b, recent_refs(prices, b, now, HOUR_MIN), "1h")
    recent = compute(b, recent_refs(prices, b, now, RECENT_MIN), "15m")
    top = day.members[:TOP_N]
    top_points = sum(c.points for c in top)
    breadth, value_weight = _value_breadth(day.members, book, prices)
    return {"index": index, "level": level, "points": round(day.points, 2),
            "actual": None if actual is None else round(actual, 2), "coverage": round(day.coverage, 3),
            "top": [{"symbol": c.symbol, "points": round(c.points, 2), "pct": round(c.pct, 2)} for c in top],
            "top_points": round(top_points, 2), "rest_points": round(day.points - top_points, 2),
            "value_breadth": None if breadth is None else round(breadth, 3),
            "value_coverage": round(value_weight, 3), "up_weight": round(day.up_weight, 3),
            "up": day.up, "down": day.down, "flat": day.flat,
            "concentration": round(day.concentration, 3), "sectors": _sector_rows(day, hour, recent),
            "fitted": b.fitted, "r2": b.r2}


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def risk_items(stale: list[str], gaps_30m: int, cuts_today: int, options: Mapping[str, dict[str, Any]],
               vol: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The risk strip: what is already flagged elsewhere, in one line. ``go`` says where a tap leads:
    "health" (the data-health dialog), "vol" (the volatility line) or a symbol (its card)."""
    thin = sorted(s for s, o in options.items() if o.get("liquidity") == "thin")
    high_iv = sorted(s for s, o in options.items() if o.get("iv") is not None and float(o["iv"]) >= OPTION_IV_CEILING)
    items = [
        {"key": "stale", "n": len(stale), "text": f"{len(stale)} stale", "go": "health", "symbols": stale[:8]},
        {"key": "gaps", "n": gaps_30m, "text": _count(gaps_30m, "gap") + " in 30 min", "go": "health", "symbols": []},
        {"key": "cuts", "n": cuts_today, "text": _count(cuts_today, "corporate-action cut"), "go": "health",
         "symbols": []},
        {"key": "thin", "n": len(thin), "text": _count(len(thin), "thin contract"), "go": thin[0] if thin else None,
         "symbols": thin},
        {"key": "iv", "n": len(high_iv), "text": f"{_count(len(high_iv), 'contract')} at IV {OPTION_IV_CEILING:.0f}%+",
         "go": high_iv[0] if high_iv else None, "symbols": high_iv},
    ]
    for item in items:
        item["warn"] = item["n"] > 0
    if vol is not None:
        items.append({"key": "vol", "n": 1, "text": f"India VIX {vol['vix']:.1f}: {vol['state']}", "go": "vol",
                      "symbols": [], "warn": vol["state"] in ("elevated", "stressed")})
    return items
