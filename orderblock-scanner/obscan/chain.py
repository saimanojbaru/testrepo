"""Which option contracts have liquidity: the Flow tab's option layer.

For one underlying (an index or a stock), the nearest expiry's calls and puts around the price:
open interest and its change since this session first read it, implied volatility backed out of
the mid price (as on the card), the spread, and gamma (delta's change for a 1% move, the quantity
that dominates on expiry day). Over the wider strip read (``WALL_STRIKES`` strikes either side):

* the call wall, the strike at or above the price with the most call open interest; the put wall,
  at or below the price with the most put open interest;
* max pain, the settlement price among those strikes at which option holders would collect the
  least (over the strikes read only, not the whole chain);
* the at-the-money straddle: what the market charges for a move by expiry, not a forecast;
* on expiry day, the pin: the strike near the price with the most open interest (``options.pin_of``).

Levels, not a plan. Tested in 0.9.1 (``scripts/chain_study.py``, NSE's end-of-day files, two years of
NIFTY and BANKNIFTY, ``evidence.CHAIN_TESTS``): the walls broke as often as any level that far away,
expiry closes were no nearer max pain or the pin than the strike at the money the evening before, and
a straddle held to expiry paid back less than its price. They describe positioning; they do not
predict. Quotes come from the broker's REST API, the same source as the card's option block; open
interest is as the broker reports it, and its change is counted from the first read this session
(from the open only when the app was running at the open).
"""

from __future__ import annotations

import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from .evidence import CHAIN_TESTS
from .net import BrokerError
from .options import (
    MAX_SPREAD_PCT,
    MIN_T_SEC,
    PIN_STRIKES,
    YEAR_SEC,
    Contract,
    OptionDesk,
    Quote,
    gamma_vega,
    implied_vol,
    liquidity_flag,
    pin_of,
)
from .sectors import is_index
from .timeutil import IST_OFFSET_SEC, fmt_ist, ist_day

_N = CHAIN_TESTS["NIFTY"]
SHOW_STRIKES = 2      # strikes either side of the money in the table
WALL_STRIKES = 10     # strikes either side read for walls, max pain and the pin
MAX_TRACKED = 5000    # open-interest baselines kept before yesterday's are dropped
LAKH = 1e5
NOTE = ("Levels, not a plan. Tested on two years of NSE end-of-day data: the walls broke as often as any level that "
        f"far away ({_N['call_wall'][0]:.0%} of next sessions against {_N['call_wall'][1]:.0%} for NIFTY's call wall), "
        "expiry closes were no nearer max pain or the pin than the strike at the money the evening before, and "
        f"NIFTY's at-the-money straddle held to expiry paid back {_N['straddle'][0]:.2f} of its price before charges. "
        "Implied volatility and gamma are estimates from the mid price.")
INDEX_NOTE = ("Not a tested signal on indices: across all six, zone trades did 0.06R a trade worse than random "
              "ones at the same minute (7,390 touches, before costs), so an index gets levels to read, never a "
              "trade to take.")


class OiBaseline:
    """The first open interest this session read for each contract, for the change column."""

    def __init__(self) -> None:
        self._first: dict[str, tuple[int, float, int]] = {}  # key -> (IST day, open interest, epoch seconds)
        self._lock = threading.Lock()  # the web, the phone and Telegram read chains from worker threads

    def change(self, key: str, oi: float, now: float) -> tuple[float, int]:
        """(change since the first read today, when that was)."""
        day = ist_day(int(now))
        with self._lock:
            hit = self._first.get(key)
            if hit is not None and hit[0] == day:
                return oi - hit[1], hit[2]
            if len(self._first) >= MAX_TRACKED:
                self._first = {k: v for k, v in self._first.items() if v[0] == day}
            self._first[key] = (day, oi, int(now))
            return 0.0, int(now)


def expiry_strip(contracts: Iterable[Contract], spot: float, now: float,
                 width: int = WALL_STRIKES) -> tuple[list[Contract], list[float], float | None]:
    """The nearest live expiry's contracts within ``width`` strikes of the money, their strikes, and
    the at-the-money strike."""
    live = [c for c in contracts if c.expiry > now]
    if not live or spot <= 0:
        return [], [], None
    expiry = min(c.expiry for c in live)
    same = [c for c in live if c.expiry == expiry]
    strikes = sorted({c.strike for c in same})
    atm = min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))
    keep = strikes[max(0, atm - width):atm + width + 1]
    wanted = set(keep)
    return [c for c in same if c.strike in wanted], keep, strikes[atm]


def walls(read: Iterable[Contract], quotes: dict[str, Quote], spot: float) -> dict[str, float | None]:
    calls, puts = [], []
    for c in read:
        q = quotes.get(c.key)
        if q is None or not q.oi:
            continue
        if c.kind == "CE" and c.strike >= spot:
            calls.append((q.oi, c.strike))
        elif c.kind == "PE" and c.strike <= spot:
            puts.append((q.oi, c.strike))
    call, put = max(calls, default=None), max(puts, default=None)
    return {"call": call[1] if call else None, "call_oi": call[0] if call else None,
            "put": put[1] if put else None, "put_oi": put[0] if put else None}


def max_pain(read: Iterable[Contract], quotes: dict[str, Quote]) -> float | None:
    """The strike (of those read) where calls and puts held to expiry would pay their holders least."""
    held = [(c, quotes[c.key].oi) for c in read if c.key in quotes and quotes[c.key].oi]
    if not held:
        return None

    def payout(settle: float) -> float:
        return sum(oi * (max(0.0, settle - c.strike) if c.kind == "CE" else max(0.0, c.strike - settle))
                   for c, oi in held)

    return min(sorted({c.strike for c, _ in held}), key=payout)


def straddle(read: Iterable[Contract], quotes: dict[str, Quote], atm: float, spot: float) -> dict[str, Any] | None:
    mids = {c.kind: quotes[c.key].mid for c in read if c.strike == atm and c.key in quotes}
    if "CE" not in mids or "PE" not in mids or spot <= 0:
        return None
    price = mids["CE"] + mids["PE"]
    return {"strike": atm, "price": round(price, 2), "move_pct": round(price / spot * 100, 2)}


def _row(c: Contract, q: Quote, spot: float, t: float, max_spread_pct: float) -> dict[str, Any]:
    mid = q.mid
    spread_pct = None if q.spread is None or mid <= 0 else round(q.spread / mid * 100, 2)
    vol = implied_vol(mid, spot, c.strike, t, c.kind == "CE") if mid > 0 else None
    gamma = gamma_vega(spot, c.strike, t, vol)[0] * spot * 0.01 if vol else None
    return {"key": c.key, "strike": c.strike, "kind": c.kind, "label": c.label, "mid": round(mid, 2),
            "oi": q.oi, "iv": None if vol is None else round(vol * 100, 1), "spread_pct": spread_pct,
            "gamma_1pct": None if gamma is None else round(gamma, 3),
            "liquidity": liquidity_flag(q, spread_pct, max_spread_pct)["liquidity"]}


def _flags(row: dict[str, Any], wall: dict[str, float | None], pin: dict[str, Any] | None) -> list[str]:
    flags = []
    if row["strike"] == wall["call" if row["kind"] == "CE" else "put"]:
        flags.append("wall")
    if pin is not None and row["strike"] == pin["strike"]:
        flags.append("pin")
    if row["liquidity"] == "thin":
        flags.append("thin")
    return flags


def chain_view(desk: OptionDesk, underlying: str, spot: float, watched: set[str], baseline: OiBaseline,
               max_spread_pct: float = MAX_SPREAD_PCT) -> dict[str, Any]:
    """The network half (contract list, one quote request): run it in a worker thread."""
    now = desk.clock()
    read, strikes, atm = expiry_strip(desk.contracts(underlying, spot, watched), spot, now)
    if not read or atm is None:
        raise BrokerError(f"no options found for {underlying}")
    quotes = desk.quotes(read, spot)
    if not quotes:
        raise BrokerError(f"no quotes for {underlying} options right now")
    expiry = read[0].expiry
    t = max(expiry - now, MIN_T_SEC) / YEAR_SEC
    i = strikes.index(atm)
    shown = set(strikes[max(0, i - SHOW_STRIKES):i + SHOW_STRIKES + 1])
    near = set(strikes[max(0, i - PIN_STRIKES):i + PIN_STRIKES + 1])
    expiry_today = ist_day(expiry) == ist_day(int(now))
    pin = pin_of([c for c in read if c.strike in near], quotes, spot) if expiry_today else None
    wall = walls(read, quotes, spot)
    rows = []
    for c in sorted(read, key=lambda c: (c.strike, c.kind)):
        q = quotes.get(c.key)
        if c.strike not in shown or q is None:
            continue
        row = _row(c, q, spot, t, max_spread_pct)
        row["oi_chg"], row["oi_since"] = baseline.change(c.key, q.oi, now) if q.oi else (None, None)
        row["flags"] = _flags(row, wall, pin)
        rows.append(row)
    return {"symbol": underlying, "spot": spot, "atm": atm, "expiry_ts": expiry, "expiry_today": expiry_today,
            "expiry": datetime.fromtimestamp(expiry + IST_OFFSET_SEC, UTC).strftime("%d %b"),
            "rows": rows, "walls": wall, "max_pain": max_pain(read, quotes),
            "straddle": straddle(read, quotes, atm, spot), "pin": pin, "strikes_read": len(strikes),
            "practice": desk.broker == "sim", "priced_at": int(now), "index": is_index(underlying),
            "note": f"{INDEX_NOTE} {NOTE}" if is_index(underlying) else NOTE}


def _oi(value: float | None) -> str:
    return "-" if value is None else f"{value / LAKH:.1f}L" if abs(value) >= LAKH else f"{value:,.0f}"


def _oi_chg(value: float | None) -> str:
    if value is None:
        return ""
    return f" ({value / LAKH:+.1f}L)" if abs(value) >= LAKH else f" ({value:+,.0f})"


def chain_text(view: dict[str, Any]) -> str:
    """The option levels as a Telegram message: no entry, no exit, no position size."""
    w, mp, st = view["walls"], view["max_pain"], view["straddle"]
    lines = [f"{'[Practice] ' if view['practice'] else ''}{view['symbol']} options, expiry {view['expiry']}"
             f"{' (EXPIRY TODAY)' if view['expiry_today'] else ''} · spot {view['spot']:,.2f} · "
             f"at the money {view['atm']:,.0f}",
             "Levels, not a plan."]
    walls_line = []
    if w["call"] is not None:
        walls_line.append(f"call wall {w['call']:,.0f} (OI {_oi(w['call_oi'])})")
    if w["put"] is not None:
        walls_line.append(f"put wall {w['put']:,.0f} (OI {_oi(w['put_oi'])})")
    if mp is not None:
        walls_line.append(f"max pain {mp:,.0f}")
    if walls_line:
        text = " · ".join(walls_line)
        lines.append(f"{text[0].upper()}{text[1:]} (over the {view['strikes_read']} strikes read)")
    if st is not None:
        lines.append(f"Straddle {st['strike']:,.0f}: {st['price']:,.2f}, a ±{st['move_pct']:.2f}% move priced "
                     "to expiry (what the market charges, not a forecast)")
    pin = view.get("pin")
    if pin:
        lines.append(f"Expiry-day pin: {pin['strike']:,.0f} holds {pin['oi_share'] * 100:.0f}% of the nearby open "
                     f"interest, {pin['distance_pct']:+.2f}% away")
    by_strike: dict[float, dict[str, dict[str, Any]]] = {}
    for r in view["rows"]:
        by_strike.setdefault(r["strike"], {})[r["kind"]] = r
    lines.append("Strike: CE OI (chg) IV spread | PE OI (chg) IV spread")
    for strike, sides in sorted(by_strike.items()):
        cells = []
        for kind in ("CE", "PE"):
            r = sides.get(kind)
            if r is None:
                cells.append("-")
                continue
            iv = "-" if r["iv"] is None else f"{r['iv']:.0f}%"
            spread = "no bid/ask" if r["spread_pct"] is None else f"{r['spread_pct']:.1f}%"
            flags = f" [{', '.join(r['flags'])}]" if r["flags"] else ""
            chg = _oi_chg(r["oi_chg"]) if (r.get("oi_since") or view["priced_at"]) < view["priced_at"] else ""
            cells.append(f"{_oi(r['oi'])}{chg} {iv} {spread}{flags}")
        mark = "*" if strike == view["atm"] else " "
        lines.append(f"{mark}{strike:,.0f}: {cells[0]} | {cells[1]}")
    since = min((r["oi_since"] for r in view["rows"] if r.get("oi_since")), default=None)
    if since is not None and since < view["priced_at"]:
        lines.append(f"OI change since {fmt_ist(since)}, this app's first read today.")
    elif since is not None:
        lines.append("OI change shows from the next read: this is the app's first read of these contracts today.")
    lines.append(view["note"])
    return "\n".join(lines)
