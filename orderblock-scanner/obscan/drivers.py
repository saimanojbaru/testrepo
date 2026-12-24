"""What is moving each index: points added by every member, grouped into sectors, and breadth.

An index is a fixed-share basket between rebalances, so a member's contribution in index points
is exact arithmetic: ``k * (price - reference)``, where ``k`` is the member's index points per
rupee (from ``index_members.py``). Contributions explain a move after the fact; whether the
shape of a move (broad or narrow) says anything about the next hour was tested separately and
is reported in the README.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .config import AUCTION_MIN, NSE_CLOSE_MIN, NSE_OPEN_MIN, PRE_OPEN_MIN
from .index_members import BASKETS, FITTED
from .models import Bar, Tick
from .sectors import sector_of
from .timeutil import ist_day, ist_seconds_of_day

RECENT_MIN = 15          # the "now" window: what moved the index over the last 15 minutes
HOUR_MIN = 60            # the Flow tab's sector rotation: points added over the last hour
TOP_MOVERS = 5           # members listed on each side (adding / dragging)
MAX_SECTORS = 8
FLAT_PCT = 0.02          # a member within +-0.02% counts as flat for breadth


# How closely the indices move together: correlation of 15-minute returns, Dec 2025 - Dec 2026
# (1-minute data, closing-auction bars left out). Options on two indices above ~0.95 are one bet.
CORRELATION: dict[tuple[str, str], float] = {
    ("NIFTY", "SENSEX"): 0.987, ("NIFTY", "BANKNIFTY"): 0.850, ("NIFTY", "BANKEX"): 0.841,
    ("NIFTY", "FINNIFTY"): 0.903, ("NIFTY", "MIDCPNIFTY"): 0.772, ("SENSEX", "BANKNIFTY"): 0.852,
    ("SENSEX", "BANKEX"): 0.849, ("SENSEX", "FINNIFTY"): 0.895, ("SENSEX", "MIDCPNIFTY"): 0.739,
    ("BANKNIFTY", "BANKEX"): 0.988, ("BANKNIFTY", "FINNIFTY"): 0.922, ("BANKNIFTY", "MIDCPNIFTY"): 0.696,
    ("BANKEX", "FINNIFTY"): 0.904, ("BANKEX", "MIDCPNIFTY"): 0.711, ("FINNIFTY", "MIDCPNIFTY"): 0.726,
}


def moves_with(index: str, top: int = 2) -> list[tuple[str, float]]:
    """The indices that move most like ``index``, closest first."""
    pairs = [(b if a == index else a, c) for (a, b), c in CORRELATION.items() if index in (a, b)]
    return sorted(pairs, key=lambda x: -x[1])[:top]


@dataclass(frozen=True, slots=True)
class Member:
    symbol: str
    k: float      # index points per rupee of the member's price
    share: float  # its weight in the index when the basket was fitted (0-1)


@dataclass(frozen=True, slots=True)
class Basket:
    index: str
    members: tuple[Member, ...]
    r2: float     # how much of the index's minute-by-minute move the fitted members explain
    level: float  # index level at the end of the fitting window
    fitted: str   # last session of the fitting window

    def price_at_fit(self, m: Member) -> float:
        return m.share * self.level / m.k


def basket(index: str) -> Basket | None:
    row = BASKETS.get(index)
    if row is None:
        return None
    r2, level, members = row
    return Basket(index, tuple(Member(s, k, share) for s, k, share in members), r2, level, FITTED)


def member_symbols() -> set[str]:
    return {m for _, _, members in BASKETS.values() for m, _, _ in members}


def weights_of(symbol: str) -> list[tuple[str, float]]:
    """Every index ``symbol`` belongs to, with its fitted weight, heaviest first."""
    out = [(index, share) for index, (_, _, members) in BASKETS.items() for s, _, share in members if s == symbol]
    return sorted(out, key=lambda x: -x[1])


class PriceBook:
    """Last price, previous close and a short minute history for every instrument the feed sends,
    including index members the scanner does not watch."""

    def __init__(self) -> None:
        self.last: dict[str, float] = {}
        self.prev: dict[str, float] = {}
        self._day: dict[str, int] = {}
        self._close: dict[str, float] = {}       # last close of the symbol's current day
        self._minutes: dict[str, deque[tuple[int, float]]] = {}
        self._value: dict[str, float] = {}       # today's average traded price x volume, as the feed reports
        self._indicative: dict[str, tuple[float, int]] = {}  # the pre-open auction's indicative price, and when
        self._opening: dict[str, tuple[float, int]] = {}     # today's open (the auction's price), and when
        self._open_field: dict[str, float] = {}  # a feed's stated open, as first seen today: it can be stale
        # The last traded price before 15:30 and the rupees traded by then, (price, when, value): the current day's,
        # and the symbol's day before once a new day starts. The research read every gap from that 15:29 price.
        self._pre_close: dict[str, tuple[float, int, float | None]] = {}
        self._session_close: dict[str, tuple[float, int, float | None]] = {}
        self._flow: dict[str, deque[tuple[int, float, float]]] = {}  # (epoch minute, rupees, volume) traded by then
        self.live_1529: set[int] = set()  # IST days the feed streamed in the 15:29 minute
        self.latest = 0  # newest exchange time seen, epoch seconds

    @property
    def now_minute(self) -> int:
        return self.latest // 60

    def on_tick(self, tick: Tick) -> None:
        self._roll(tick.symbol, tick.ts)
        self._note_auction(tick)
        self.last[tick.symbol] = tick.price
        self._close[tick.symbol] = tick.price
        if tick.prev_close:
            self.prev[tick.symbol] = tick.prev_close  # the exchange's figure beats our own
        if tick.atp and tick.cum_volume:
            self._value[tick.symbol] = tick.atp * tick.cum_volume
            self._mark_flow(tick.symbol, tick.ts, tick.atp * tick.cum_volume, tick.cum_volume)
        self._mark(tick.symbol, tick.ts, tick.price)
        self._mark_close(tick.symbol, tick.ts, tick.price)

    def on_bar(self, bar: Bar) -> None:
        if bar.tf != 1:
            return
        self._roll(bar.symbol, bar.start)
        self.last[bar.symbol] = bar.close
        self._close[bar.symbol] = bar.close
        self._mark(bar.symbol, bar.start + 60, bar.close)

    def feed_value(self, symbol: str) -> float | None:
        """Rupees traded today, as the exchange's average traded price times volume (when the feed sends them)."""
        return self._value.get(symbol)

    def _roll(self, symbol: str, ts: int) -> None:
        day = ist_day(ts)
        seen = self._day.get(symbol)
        if seen == day:
            return
        if seen is not None and seen < day and symbol in self._close:
            self.prev[symbol] = self._close[symbol]
        self._day[symbol] = day
        before = self._pre_close.pop(symbol, None)
        if before is not None and ist_day(before[1]) < day:
            self._session_close[symbol] = before
        self._minutes.pop(symbol, None)
        self._flow.pop(symbol, None)
        self._value.pop(symbol, None)
        for daily in (self._indicative, self._opening, self._open_field):
            daily.pop(symbol, None)

    def _note_auction(self, tick: Tick) -> None:
        """The pre-open auction's price: indicative while orders are taken (09:00-09:08), then the day's open.

        Upstox sends the indicative price itself (``iep``). Kite states the day's open, and its forum says the
        auction's price lands there only once it is out, so a Kite open before 09:08 counts once it has moved (the
        first one seen can be yesterday's). From 09:08 to 09:15 nothing trades, so the last price is the auction's."""
        symbol, minute = tick.symbol, ist_seconds_of_day(tick.ts) // 60
        if minute >= NSE_CLOSE_MIN:
            return
        if minute < PRE_OPEN_MIN:  # before the pre-open, a stated open is yesterday's
            if tick.open:
                self._open_field.setdefault(symbol, tick.open)
            return
        if minute >= NSE_OPEN_MIN:
            if tick.open and symbol not in self._opening:  # started late: the open a feed states is the auction's
                self._opening[symbol] = (tick.open, tick.ts)
            return
        if minute >= AUCTION_MIN:
            self._opening[symbol] = (tick.price, tick.ts)
            return
        if tick.iep:
            self._indicative[symbol] = (tick.iep, tick.ts)
        elif tick.open and tick.open != self._open_field.setdefault(symbol, tick.open):
            self._indicative[symbol] = (tick.open, tick.ts)

    def indicative(self, symbol: str) -> tuple[float, int] | None:
        """The pre-open auction's latest indicative price today, and when it came (None if the feed sent none)."""
        return self._indicative.get(symbol)

    def opening(self, symbol: str) -> tuple[float, int] | None:
        """Today's open, the price the pre-open auction matched at, and when the app saw it."""
        return self._opening.get(symbol)

    def _mark(self, symbol: str, ts: int, price: float) -> None:
        self.latest = max(self.latest, ts)
        minute = ts // 60
        ring = self._minutes.setdefault(symbol, deque(maxlen=HOUR_MIN + 2))
        if ring and ring[-1][0] == minute:
            ring[-1] = (minute, price)
        else:
            ring.append((minute, price))

    def _mark_close(self, symbol: str, ts: int, price: float) -> None:
        """The continuous session's last price so far (09:15 to 15:29), and whether the feed reached 15:29."""
        minute = ist_seconds_of_day(ts) // 60
        if not NSE_OPEN_MIN <= minute < NSE_CLOSE_MIN:
            return
        self._pre_close[symbol] = (price, ts, self._value.get(symbol))
        if minute == NSE_CLOSE_MIN - 1:
            self.live_1529.add(ist_day(ts))

    def _mark_flow(self, symbol: str, ts: int, value: float, volume: float) -> None:
        minute = ts // 60
        ring = self._flow.setdefault(symbol, deque(maxlen=HOUR_MIN + 2))
        if ring and ring[-1][0] == minute:
            ring[-1] = (minute, value, volume)
        else:
            ring.append((minute, value, volume))

    def close_refs(self, day: int) -> tuple[dict[str, float], dict[str, float]] | None:
        """``day``'s last traded price before 15:30 for each symbol, and the rupees crore it traded by then, when the
        feed streamed in that day's 15:29 minute (None otherwise: the prices could be hours old)."""
        if day not in self.live_1529:
            return None
        prices: dict[str, float] = {}
        values: dict[str, float] = {}
        for table in (self._session_close, self._pre_close):
            for symbol, (price, ts, value) in table.items():
                if ist_day(ts) == day:
                    prices[symbol] = price
                    if value:
                        values[symbol] = round(value / 1e7, 1)
        return prices, values

    def vwap(self, symbol: str, start: int, end: int) -> tuple[float, str] | None:
        """The average price from ``start`` to ``end`` (epoch seconds on whole minutes): weighted by volume, from the
        rupees and volume the feed reports, as (price, "vwap"); when it reports none, the mean of each minute's last
        price, as (price, "minutes"). None when the app's record does not reach back to ``start``."""
        first, last = start // 60, end // 60
        flow = self._flow.get(symbol)
        if flow and flow[0][0] < first:
            before = [m for m in flow if m[0] < first][-1]
            final = [m for m in flow if m[0] < last][-1]
            if final[2] > before[2]:
                return (final[1] - before[1]) / (final[2] - before[2]), "vwap"
        ring = self._minutes.get(symbol)
        if not ring or ring[0][0] > first:
            return None
        prices = [self.at(symbol, m * 60) for m in range(first, last)]
        known = [p for p in prices if p is not None]
        return (sum(known) / len(known), "minutes") if len(known) == len(prices) and known else None

    def ago(self, symbol: str, now_minute: int, minutes: int) -> float | None:
        """The price ``minutes`` before ``now_minute`` (the latest price at or before then)."""
        ring = self._minutes.get(symbol)
        if not ring:
            return None
        cut = now_minute - minutes
        found = None
        for minute, price in ring:
            if minute > cut:
                break
            found = price
        return found if found is not None else ring[0][1]  # younger than the window: since first print

    def at(self, symbol: str, ts: int, stale_min: int = 10) -> float | None:
        """The last price seen in ``ts``'s minute or before it, or None when the record does not reach back to
        ``ts`` or that price is more than ``stale_min`` minutes older than ``ts`` (a gap, a holiday)."""
        ring = self._minutes.get(symbol)
        cut = ts // 60
        if not ring or ring[0][0] > cut:
            return None
        found = ring[0]
        for entry in ring:
            if entry[0] > cut:
                break
            found = entry
        return found[1] if cut - found[0] <= stale_min else None

    def has(self, symbol: str) -> bool:
        """Whether the feed has sent this instrument at all."""
        return symbol in self.last

    def minutes(self, symbol: str) -> tuple[tuple[int, float], ...]:
        """The last price seen in each minute (epoch minute, price) over about the last hour, oldest first."""
        return tuple(self._minutes.get(symbol, ()))

    def day_of(self, symbol: str) -> int | None:
        """The Indian day of the newest price seen for ``symbol`` (its previous close is the close before it)."""
        return self._day.get(symbol)


@dataclass(frozen=True, slots=True)
class Contribution:
    symbol: str
    sector: str
    points: float
    pct: float        # the member's own % move over the window
    weight: float     # its live weight in the index (0-1)


@dataclass(frozen=True, slots=True)
class Drivers:
    index: str
    window: str                    # "day" (vs previous close) or "15m"
    points: float                  # sum of member contributions
    actual: float | None           # the index's own move over the window, when known
    coverage: float                # share of index weight with live prices (0-1)
    up: int
    down: int
    flat: int
    up_weight: float               # share of covered weight in rising members (0-1)
    concentration: float           # top three's share of the points in the move's direction
    members: tuple[Contribution, ...]   # every priced member, biggest |points| first
    sectors: tuple[tuple[str, float, int], ...]   # (sector, points, members), biggest |points| first

    def as_dict(self) -> dict[str, Any]:
        adding = [c for c in self.members if c.points > 0][:TOP_MOVERS]
        dragging = [c for c in self.members if c.points < 0][:TOP_MOVERS]
        return {
            "index": self.index, "window": self.window,
            "points": round(self.points, 2),
            "actual": round(self.actual, 2) if self.actual is not None else None,
            "coverage": round(self.coverage, 3),
            "up": self.up, "down": self.down, "flat": self.flat,
            "up_weight": round(self.up_weight, 3),
            "concentration": round(self.concentration, 3),
            "adding": [_contrib_dict(c) for c in adding],
            "dragging": [_contrib_dict(c) for c in dragging],
            "sectors": [{"sector": s, "points": round(p, 2), "n": n} for s, p, n in self.sectors[:MAX_SECTORS]],
        }


def _contrib_dict(c: Contribution) -> dict[str, Any]:
    return {"symbol": c.symbol, "sector": c.sector, "points": round(c.points, 2), "pct": round(c.pct, 2),
            "weight": round(c.weight, 4)}


def compute(b: Basket, refs: Mapping[str, tuple[float, float]], window: str = "day",
            actual: float | None = None) -> Drivers:
    """``refs`` maps member symbol -> (reference price, last price) for the window."""
    contribs: list[Contribution] = []
    covered = 0.0
    caps: dict[str, float] = {}
    for m in b.members:
        pair = refs.get(m.symbol)
        if pair is None or not pair[0]:
            continue
        covered += m.share
        caps[m.symbol] = m.k * pair[1]
    total_cap = sum(caps.values()) or 1.0
    up = down = flat = 0
    up_cap = 0.0
    for m in b.members:
        if m.symbol not in caps:
            continue
        ref, last = refs[m.symbol]
        pct = (last - ref) / ref * 100
        if pct > FLAT_PCT:
            up += 1
            up_cap += caps[m.symbol]
        elif pct < -FLAT_PCT:
            down += 1
        else:
            flat += 1
        contribs.append(Contribution(m.symbol, sector_of(m.symbol), m.k * (last - ref), pct,
                                     caps[m.symbol] / total_cap))
    contribs.sort(key=lambda c: -abs(c.points))
    points = sum(c.points for c in contribs)
    return Drivers(b.index, window, points, actual, min(1.0, covered / (sum(m.share for m in b.members) or 1)),
                   up, down, flat, up_cap / total_cap, _concentration(contribs, points),
                   tuple(contribs), _by_sector(contribs))


def _concentration(contribs: Iterable[Contribution], points: float) -> float:
    """Share of the points pushing in the move's direction that its three biggest members carry (0-1).
    Measured against all same-direction points, not the net move, so it stays meaningful when gains
    and losses nearly cancel."""
    if abs(points) < 1e-9:
        return 0.0
    sign = 1 if points > 0 else -1
    same = sorted((c.points * sign for c in contribs if c.points * sign > 0), reverse=True)
    return sum(same[:3]) / sum(same)


def _by_sector(contribs: Iterable[Contribution]) -> tuple[tuple[str, float, int], ...]:
    sums: dict[str, list[float]] = {}
    for c in contribs:
        sums.setdefault(c.sector, []).append(c.points)
    rows = [(s, sum(v), len(v)) for s, v in sums.items()]
    return tuple(sorted(rows, key=lambda r: -abs(r[1])))


def day_refs(book: PriceBook, b: Basket) -> dict[str, tuple[float, float]]:
    return {m.symbol: (book.prev[m.symbol], book.last[m.symbol])
            for m in b.members if m.symbol in book.prev and m.symbol in book.last}


def recent_refs(book: PriceBook, b: Basket, now_minute: int, minutes: int = RECENT_MIN
                ) -> dict[str, tuple[float, float]]:
    out = {}
    for m in b.members:
        last = book.last.get(m.symbol)
        then = book.ago(m.symbol, now_minute, minutes)
        if last is not None and then:
            out[m.symbol] = (then, last)
    return out


def snapshot(book: PriceBook) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Both windows for every index with a basket, ready for the pulse message, plus each member's
    place in every index it belongs to (weight and points today) for its stock card."""
    out: dict[str, dict[str, Any]] = {}
    places: dict[str, list[dict[str, Any]]] = {}
    for index in BASKETS:
        b = basket(index)
        if b is None:  # pragma: no cover - BASKETS keys always build
            continue
        level, prev = book.last.get(index), book.prev.get(index)
        day_actual = level - prev if level is not None and prev else None
        now_minute = book.now_minute
        then = book.ago(index, now_minute, RECENT_MIN)
        recent_actual = level - then if level is not None and then else None
        day = compute(b, day_refs(book, b), "day", day_actual)
        recent = compute(b, recent_refs(book, b, now_minute), "15m", recent_actual)
        out[index] = {"day": day.as_dict(), "15m": recent.as_dict(), "r2": b.r2, "fitted": b.fitted,
                      "members": len(b.members)}
        for c in day.members:
            places.setdefault(c.symbol, []).append({"index": index, "weight": round(c.weight, 4),
                                                    "points": round(c.points, 2)})
    for rows in places.values():
        rows.sort(key=lambda r: -r["weight"])
    return out, places
