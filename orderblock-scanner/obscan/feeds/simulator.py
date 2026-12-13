"""Synthetic market for demos and tests. NOT real prices.

Two profiles:
  * ``market``: regime-switching drift, volatility clustering and occasional impulse moves,
    so swings, structure breaks and order blocks appear at a realistic pace;
  * ``random_walk``: zero drift, constant volatility. No pattern here can have an edge,
    which makes it the control group for ``obscan evaluate``.
"""

from __future__ import annotations

import asyncio
import math
import random
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
from statistics import fmean

from ..bars import TickAggregator
from ..config import NSE_CLOSE_MIN, NSE_OPEN_MIN
from ..drivers import Basket, basket
from ..indices import BY_SYMBOL, INDEX_SYMBOLS, canonical_index
from ..models import Bar, Heartbeat, Tick
from ..sectors import sector_of
from ..timeutil import day_start_utc, ist_day
from .base import FeedEvent

TICK_SIZE = 0.05
DEFAULT_SYMBOLS = {
    # Illustrative starting prices only; the simulator does not know real prices.
    "RELIANCE": 1400.0, "HDFCBANK": 1750.0, "ICICIBANK": 1300.0, "INFY": 1600.0,
    "TCS": 3500.0, "SBIN": 800.0, "AXISBANK": 1150.0, "BHARTIARTL": 1800.0,
    "LT": 3600.0, "ITC": 420.0, "KOTAKBANK": 2000.0, "TATAMOTORS": 700.0,
    "MARUTI": 12000.0, "BAJFINANCE": 900.0, "HINDUNILVR": 2400.0, "SUNPHARMA": 1700.0,
}
MARKET_SYMBOLS = {
    # A wider practice universe for the market view (``SimulatedFeed.market()``).
    **{k: v for k, v in DEFAULT_SYMBOLS.items() if k != "TATAMOTORS"}, "TMPV": 700.0,  # Tata Motors demerged
    "WIPRO": 260.0, "HCLTECH": 1650.0, "TECHM": 1500.0, "BANKBARODA": 250.0, "PNB": 110.0,
    "CANBK": 110.0, "TATASTEEL": 160.0, "JSWSTEEL": 1050.0, "HINDALCO": 750.0, "VEDL": 450.0,
    "ONGC": 245.0, "BPCL": 330.0, "NTPC": 340.0, "POWERGRID": 290.0, "TATAPOWER": 400.0,
    "CIPLA": 1500.0, "DRREDDY": 1250.0, "EICHERMOT": 7000.0, "M&M": 3400.0, "BAJAJ-AUTO": 8800.0,
    "TVSMOTOR": 3400.0, "HAL": 4600.0, "BEL": 400.0, "DLF": 760.0, "TITAN": 3600.0,
    "ASIANPAINT": 2400.0, "NESTLEIND": 1200.0, "ULTRACEMCO": 12000.0, "ADANIPORTS": 1450.0,
    "ANGELONE": 2600.0, "BSE": 2400.0,
}
# Practice indices are the fitted baskets (``index_members.py``): level = fitted level plus each
# member's points per rupee times its simulated price change, so the drivers add up exactly.
# An index without a basket falls back to an equal-weighted relative of these members.
_BANKS = ("BANK", "PSU BANK")
INDEX_MEMBERS: dict[str, tuple[str, ...] | None] = {
    "NIFTY": None,  # every simulated stock
    "SENSEX": tuple("RELIANCE HDFCBANK ICICIBANK INFY TCS SBIN AXISBANK BHARTIARTL LT ITC KOTAKBANK TMPV "
                    "MARUTI BAJFINANCE HINDUNILVR SUNPHARMA HCLTECH TECHM TATASTEEL NTPC POWERGRID M&M TITAN "
                    "ASIANPAINT ULTRACEMCO ADANIPORTS BEL NESTLEIND".split()),
    "BANKNIFTY": _BANKS,
    "BANKEX": _BANKS,
    "FINNIFTY": (*_BANKS, "NBFC", "INSURANCE", "CAP MKTS"),
    "MIDCPNIFTY": tuple("PNB CANBK BANKBARODA TVSMOTOR DLF HAL BEL ANGELONE BSE VEDL TATAPOWER".split()),
}
INDEX_TICK_OFFSETS = (8, 20, 32, 44, 56)  # seconds into each minute
BASE_MINUTE_VOL = 0.0006  # with drift, impulses and market moves: ~1.8% daily, like a liquid large cap
MARKET_SHOCK = 0.45   # share of a stock's per-minute volatility that the whole market shares
SECTOR_SHOCK = 0.35   # and that its sector shares


@dataclass(slots=True)
class _SymbolState:
    """Private mutable random-walk state for one simulated instrument."""

    symbol: str
    price: float
    base_vol: float
    vol: float
    drift: float = 0.0
    impulse_left: int = 0
    impulse_drift: float = 0.0
    cum_volume: float = 0.0
    traded_value: float = 0.0  # price x volume today, for the average traded price a real feed reports
    day: int | None = None
    has_volume: bool = True


def _round_tick(price: float) -> float:
    return round(round(price / TICK_SIZE) * TICK_SIZE, 2)


def _is_weekday(day: int) -> bool:
    return (day + 3) % 7 < 5  # 1970-01-01 was a Thursday


class SimulatedFeed:
    name = "simulated"
    needs_wall_clock = False

    def __init__(
        self,
        symbols: list[str] | None = None,
        seed: int = 7,
        speed: float = 60.0,
        warmup_days: int = 3,
        start_day: int | None = None,
        profile: str = "market",
        live_days: int | None = None,
        extras: list[str] | None = None,
    ) -> None:
        if profile not in ("market", "random_walk"):
            raise ValueError("profile must be 'market' or 'random_walk'")
        if speed <= 0:
            raise ValueError("speed must be positive")
        self.symbols = list(symbols or DEFAULT_SYMBOLS)
        self.extras = [e for e in (extras or []) if e not in self.symbols]  # priced for index drivers only
        self.speed = speed
        self.profile = profile
        self.warmup_days = warmup_days
        self.live_days = live_days
        self._rng = random.Random(seed)
        everyone = [*self.symbols, *self.extras]
        stocks = [s for s in everyone if not canonical_index(s)]
        self._baskets = {s: b for s in self.symbols if (i := canonical_index(s)) and (b := basket(i))
                         and any(m.symbol in stocks for m in b.members)}
        self._fit_px = _fit_prices(self._baskets.values())
        self._members = {s: m for s in self.symbols if canonical_index(s) and s not in self._baskets
                         and (m := _members_of(s, stocks))}
        self._states = {s: self._new_state(s) for s in everyone if s not in self._members and s not in self._baskets}
        self._base_px = {s: st.price for s, st in self._states.items()}
        self._prev_close: dict[str, float] = {}   # stocks' previous session close, sent on ticks
        self._index_prev: dict[str, float] = {}
        self._index_last: dict[str, float] = {}
        self._day: int | None = None
        self._sector = {s: sector_of(s) for s in everyone}
        self._market_drift = 0.0
        self._aggs = {s: TickAggregator(s, NSE_OPEN_MIN, NSE_CLOSE_MIN) for s in everyone}
        first = start_day if start_day is not None else ist_day(1_767_225_600)  # 2026-01-01
        self._days = self._trading_days(first)
        self._closed = False

    @classmethod
    def market(cls, **kwargs) -> SimulatedFeed:
        """The wider practice universe and the six indices, so the market screen has something to show."""
        from ..drivers import member_symbols

        return cls(symbols=[*INDEX_SYMBOLS, *MARKET_SYMBOLS], extras=sorted(member_symbols()), **kwargs)

    async def history(self) -> list[Bar]:
        return self.bars(self.warmup_days)

    async def stream(self) -> AsyncIterator[FeedEvent]:
        delay = 60.0 / self.speed
        days_done = 0
        while not self._closed and (self.live_days is None or days_done < self.live_days):
            day = next(self._days)
            for minute in range(NSE_CLOSE_MIN - NSE_OPEN_MIN):
                for tick in self._minute_ticks(day, minute):
                    yield tick
                yield Heartbeat(day_start_utc(day) + (NSE_OPEN_MIN + minute + 1) * 60 + 5)
                if delay > 0.0005:
                    await asyncio.sleep(delay)
                if self._closed:
                    return
            days_done += 1

    def bars(self, days: int) -> list[Bar]:
        """Generate ``days`` sessions of closed 1-minute bars synchronously (for evaluation)."""
        bars: list[Bar] = []
        for _ in range(days):
            day = next(self._days)
            for minute in range(NSE_CLOSE_MIN - NSE_OPEN_MIN):
                for tick in self._minute_ticks(day, minute):
                    bars.extend(self._aggs[tick.symbol].on_tick(tick))
            bars.extend(self._flush_all(day_start_utc(day) + NSE_CLOSE_MIN * 60 + 60))
        bars.sort(key=lambda b: (b.start, b.symbol))
        return bars

    async def close(self) -> None:
        self._closed = True

    # ----- generation ---------------------------------------------------------------
    def _new_state(self, symbol: str) -> _SymbolState:
        index = canonical_index(symbol)
        if index:  # an index without simulated members: its own random walk, no volume
            return _SymbolState(symbol, BY_SYMBOL[index].level, BASE_MINUTE_VOL * 0.6, BASE_MINUTE_VOL * 0.6,
                                has_volume=False)
        price = self._fit_px.get(symbol) or MARKET_SYMBOLS.get(symbol) or 100 + self._rng.random() * 2000
        per_minute_vol = BASE_MINUTE_VOL
        return _SymbolState(symbol, price, per_minute_vol, per_minute_vol)

    def _trading_days(self, first: int):
        day = first
        while True:
            if _is_weekday(day):
                yield day
            day += 1

    def _flush_all(self, now: int) -> list[Bar]:
        out: list[Bar] = []
        for agg in self._aggs.values():
            out.extend(agg.flush(now, 0))
        return out

    def _minute_ticks(self, day: int, minute: int) -> list[Tick]:
        start = day_start_utc(day) + (NSE_OPEN_MIN + minute) * 60
        ticks: list[Tick] = []
        session_minutes = NSE_CLOSE_MIN - NSE_OPEN_MIN
        if day != self._day:
            self._roll_day(day)
        common = self._common_moves()
        before = {s: st.price for s, st in self._states.items()}
        for state in self._states.values():
            self._evolve_regime(state)
            shared = common.get("", 0.0) + common.get(self._sector[state.symbol], 0.0)
            ticks.extend(self._ticks_for(state, start, minute / session_minutes, shared))
        if self._members or self._baskets:
            ticks.extend(self._index_ticks(start, before, ticks))
        ticks.sort(key=lambda t: t.ts)
        return ticks

    def _roll_day(self, day: int) -> None:
        """A new session: yesterday's last prices become today's previous closes, and each basket
        index's previous close is computed from its members' so that the drivers add up exactly."""
        for state in self._states.values():
            if state.day is not None:
                self._prev_close[state.symbol] = _round_tick(state.price)
            state.day, state.cum_volume, state.traded_value = day, 0.0, 0.0
        self._index_prev = dict(self._index_last)
        if self._prev_close:
            for index, b in self._baskets.items():
                self._index_prev[index] = round(b.level + sum(
                    m.k * (self._prev_close[m.symbol] - self._base_px[m.symbol])
                    for m in b.members if m.symbol in self._prev_close), 2)
        self._day = day

    def _index_ticks(self, start: int, before: dict[str, float], ticks: list[Tick]) -> list[Tick]:
        """Index prints a few times a minute from its members' latest prices. No volume, like a real index."""
        paths: dict[str, list[Tick]] = {}
        for t in ticks:
            paths.setdefault(t.symbol, []).append(t)
        out = []
        for off in INDEX_TICK_OFFSETS:
            cut = start + off
            now = {s: _price_at(paths.get(s, ()), cut, before[s]) for s in self._base_px}
            for index, members in self._members.items():
                rel = fmean(now[m] / self._base_px[m] for m in members)
                out.append(Tick(index, cut, _round_tick(BY_SYMBOL[canonical_index(index)].level * rel)))
            for index, b in self._baskets.items():
                level = b.level + sum(m.k * (now[m.symbol] - self._base_px[m.symbol])
                                      for m in b.members if m.symbol in now)
                out.append(Tick(index, cut, round(level, 2), prev_close=self._index_prev.get(index)))
        self._index_last.update((t.symbol, t.price) for t in out)
        return out

    def _common_moves(self) -> dict[str, float]:
        """This minute's market-wide ("") and per-sector log moves; zero for the random walk."""
        if self.profile == "random_walk":
            return {}
        rng, base = self._rng, BASE_MINUTE_VOL
        if rng.random() < 1 / 60:
            self._market_drift = rng.gauss(0, base * 0.06)
        moves = {"": self._market_drift + rng.gauss(0, base * MARKET_SHOCK)}
        for sector in sorted(set(self._sector.values())):
            moves[sector] = rng.gauss(0, base * SECTOR_SHOCK)
        return moves

    def _evolve_regime(self, s: _SymbolState) -> None:
        rng = self._rng
        if self.profile == "random_walk":
            s.drift, s.vol = 0.0, s.base_vol
            return
        if rng.random() < 1 / 45:
            s.drift = rng.gauss(0, s.base_vol * 0.08)
        s.vol = max(s.base_vol * 0.5, min(s.base_vol * 2.5,
                    s.vol * math.exp(rng.gauss(0, 0.08)) * 0.98 + s.base_vol * 0.02))
        if s.impulse_left == 0 and rng.random() < 1 / 110:
            s.impulse_left = rng.randint(2, 5)
            s.impulse_drift = rng.choice((-1, 1)) * s.base_vol * rng.uniform(1.2, 2.2)
        elif s.impulse_left > 0:
            s.impulse_left -= 1

    def _ticks_for(self, s: _SymbolState, start: int, day_frac: float, shared: float = 0.0) -> list[Tick]:
        rng = self._rng
        n = rng.randint(4, 10)
        drift = s.drift + (s.impulse_drift if s.impulse_left > 0 else 0.0)
        u_shape = 1.0 + 1.6 * (2 * day_frac - 1) ** 2  # heavier volume at open and close
        impulse_mult = 2.5 if s.impulse_left > 0 else 1.0
        minute_volume = 4000 * u_shape * impulse_mult * rng.uniform(0.6, 1.4)
        offsets = sorted(rng.sample(range(1, 59), n))
        ticks = []
        for off in offsets:
            step = (drift + shared) / n + s.vol / math.sqrt(n) * rng.gauss(0, 1)
            s.price = max(TICK_SIZE, s.price * math.exp(step))
            price = _round_tick(s.price)
            prev = self._prev_close.get(s.symbol)
            if not s.has_volume:
                ticks.append(Tick(s.symbol, start + off, price, prev_close=prev))
                continue
            qty = max(1.0, round(minute_volume / n * rng.uniform(0.5, 1.5)))
            s.cum_volume += qty
            s.traded_value += qty * price
            spread = TICK_SIZE * rng.choice((1, 1, 2))
            at_ask = step > 0 if rng.random() < 0.7 else step <= 0
            bid = price - spread if at_ask else price
            ask = price if at_ask else price + spread
            ticks.append(Tick(s.symbol, start + off, price, cum_volume=s.cum_volume,
                              bid=round(bid, 2), ask=round(ask, 2), prev_close=prev,
                              atp=round(s.traded_value / s.cum_volume, 2)))
        return ticks


def _fit_prices(baskets: Iterable[Basket]) -> dict[str, float]:
    """Each basket member's real price at the end of the fitting window, as a starting point."""
    return {m.symbol: b.price_at_fit(m) for b in baskets for m in b.members}


def _members_of(index_symbol: str, stocks: list[str]) -> tuple[str, ...]:
    spec = INDEX_MEMBERS[canonical_index(index_symbol) or ""]
    if spec is None:
        return tuple(stocks)
    return tuple(s for s in stocks if s in spec or sector_of(s) in spec)


def _price_at(path, cut: int, default: float) -> float:
    price = default
    for t in path:
        if t.ts > cut:
            break
        price = t.price
    return price
