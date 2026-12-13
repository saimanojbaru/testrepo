"""The plan in option terms: which contract, what it costs, and what the stop and target mean.

For a stock or index plan the overlay picks the nearest expiry's at-the-money and next
out-of-the-money call (bull) or put (bear), reads its quote (bid, ask, last, open interest),
backs out the implied volatility from the mid price, and reprices the option with Black-Scholes
at the plan's stop and target, at the same volatility and time. That gives, per lot:

* the premium and the bid-ask spread, and the spread as a share of the plan's risk;
* the loss if the underlying reaches the stop and the gain if it reaches the target;
* approximate charges (brokerage, STT, exchange fees, GST, stamp duty at 2025 rates);
* the reward-to-risk after costs, delta, theta per day, and lots for the user's risk per trade.

The backtest found the best setup's edge is about +0.1R before costs on held-out stocks, so
the cost lines are the ones to read first: when the spread alone is a large part of the risk,
the setup cannot pay for itself in that contract.

Estimates, not quotes for execution: volatility is held fixed, dividends are ignored and the
rate is a constant. Contract lists come from the broker's instrument master; quotes from its
REST API (polled when a card is opened, not streamed).
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import math
import time
import urllib.parse
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from .net import BrokerError, Http, get_json
from .timeutil import IST_OFFSET_SEC, ist_day

if TYPE_CHECKING:
    from .engine import SymbolEngine

RATE = 0.065                  # annual risk-free rate used for pricing
YEAR_SEC = 365 * 86400
MIN_T_SEC = 1800              # never price with less than half an hour to expiry
BROKERAGE_PER_ORDER = 20.0    # flat discount-broker brokerage, rupees
STT_SELL = 0.001              # on the sell-side premium
EXCHANGE_FEE = 0.000355       # of premium turnover, both sides (NSE options)
GST = 0.18                    # on brokerage and exchange fees
STAMP_BUY = 0.00003           # on the buy-side premium
QUOTE_TTL_SEC = 5.0
EXPIRY_CLOSE_MIN = 15 * 60 + 30
UPSTOX_API = "https://api.upstox.com"
KITE_API = "https://api.kite.trade"
UPSTOX_MASTERS = {"NSE": "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz",
                  "BSE": "https://assets.upstox.com/market-quote/instruments/exchange/BSE.json.gz"}
BSE_UNDERLYINGS = ("SENSEX", "BANKEX")
# Mean R per trade before costs, by grade, with live timing (entry at the alert bar's close) and a
# 2R target, on 102 stocks the grade was not designed on (Dec 2025 - Dec 2026, 1-minute data).
# Set against each contract's costs in R, it gives a rough expected value per trade.
GRADE_EDGE_R = {"A": 0.12, "B": 0.01, "C": 0.03}
INDEX_STOP_PCT = 0.3          # an index card without a zone on that side: price a 0.3% adverse move


@dataclass(frozen=True, slots=True)
class Contract:
    key: str          # broker instrument id: "NSE_FO|59306" (Upstox) or "NFO:NIFTY26D2228700CE" (Kite)
    underlying: str   # the app's symbol: NIFTY, RELIANCE, ...
    kind: str         # CE or PE
    strike: float
    expiry: int       # epoch seconds at the expiry day's close
    lot: int
    label: str


@dataclass(frozen=True, slots=True)
class Quote:
    ltp: float
    bid: float | None
    ask: float | None
    oi: float = 0.0
    volume: float = 0.0

    @property
    def mid(self) -> float:
        if self.bid and self.ask and self.ask >= self.bid:
            return (self.bid + self.ask) / 2
        return self.ltp

    @property
    def spread(self) -> float | None:
        return self.ask - self.bid if self.bid and self.ask and self.ask >= self.bid else None


# ----- pricing ------------------------------------------------------------------------------------
def _cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _pdf(x: float) -> float:
    return math.exp(-x * x / 2) / math.sqrt(2 * math.pi)


def bs_price(spot: float, strike: float, t: float, vol: float, call: bool, rate: float = RATE) -> float:
    if t <= 0 or vol <= 0:
        return max(0.0, spot - strike) if call else max(0.0, strike - spot)
    d1 = (math.log(spot / strike) + (rate + vol * vol / 2) * t) / (vol * math.sqrt(t))
    d2 = d1 - vol * math.sqrt(t)
    if call:
        return spot * _cdf(d1) - strike * math.exp(-rate * t) * _cdf(d2)
    return strike * math.exp(-rate * t) * _cdf(-d2) - spot * _cdf(-d1)


def implied_vol(price: float, spot: float, strike: float, t: float, call: bool) -> float | None:
    """Bisection between 1% and 500%; None when the price is below intrinsic value or above any vol."""
    lo, hi = 0.01, 5.0
    if price <= 0 or bs_price(spot, strike, t, lo, call) > price or bs_price(spot, strike, t, hi, call) < price:
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if bs_price(spot, strike, t, mid, call) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def delta_theta(spot: float, strike: float, t: float, vol: float, call: bool) -> tuple[float, float]:
    """Delta, and theta in rupees per calendar day."""
    d1 = (math.log(spot / strike) + (RATE + vol * vol / 2) * t) / (vol * math.sqrt(t))
    d2 = d1 - vol * math.sqrt(t)
    decay = -spot * _pdf(d1) * vol / (2 * math.sqrt(t))
    if call:
        return _cdf(d1), (decay - RATE * strike * math.exp(-RATE * t) * _cdf(d2)) / 365
    return _cdf(d1) - 1, (decay + RATE * strike * math.exp(-RATE * t) * _cdf(-d2)) / 365


def charges(buy: float, sell: float, lots: int, lot: int) -> float:
    """Approximate round-trip charges in rupees for buying and selling ``lots`` lots."""
    qty = lots * lot
    turnover = (buy + sell) * qty
    exchange = EXCHANGE_FEE * turnover
    return (2 * BROKERAGE_PER_ORDER + STT_SELL * sell * qty + exchange
            + GST * (2 * BROKERAGE_PER_ORDER + exchange) + STAMP_BUY * buy * qty)


# ----- choosing contracts --------------------------------------------------------------------------
def expiry_ts(day: str) -> int:
    """'2026-12-29' -> epoch seconds at 15:30 IST that day."""
    d = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC)
    return int(d.timestamp()) - IST_OFFSET_SEC + EXPIRY_CLOSE_MIN * 60


def pick(contracts: Iterable[Contract], kind: str, spot: float, now: float, n_otm: int = 1) -> list[Contract]:
    """The nearest live expiry's ATM strike and the next ``n_otm`` out of the money, for one side."""
    side = [c for c in contracts if c.kind == kind and c.expiry > now]
    if not side or spot <= 0:
        return []
    expiry = min(c.expiry for c in side)
    chain = sorted((c for c in side if c.expiry == expiry), key=lambda c: c.strike)
    atm = min(range(len(chain)), key=lambda i: abs(chain[i].strike - spot))
    step = 1 if kind == "CE" else -1  # out of the money: higher strikes for calls, lower for puts
    picked = [chain[atm]]
    for i in range(1, n_otm + 1):
        j = atm + step * i
        if 0 <= j < len(chain):
            picked.append(chain[j])
    return picked


def overlay(contract: Contract, quote: Quote, spot: float, entry: float, stop: float, target: float | None,
            now: float, risk_per_trade: float = 0.0) -> dict[str, Any]:
    call = contract.kind == "CE"
    t = max(contract.expiry - now, MIN_T_SEC) / YEAR_SEC
    mid = quote.mid
    out: dict[str, Any] = {
        "key": contract.key, "label": contract.label, "kind": contract.kind, "strike": contract.strike,
        "expiry": datetime.fromtimestamp(contract.expiry + IST_OFFSET_SEC, UTC).strftime("%d %b"),
        "expiry_today": ist_day(contract.expiry) == ist_day(int(now)), "lot": contract.lot,
        "ltp": quote.ltp, "bid": quote.bid, "ask": quote.ask, "mid": round(mid, 2), "oi": quote.oi,
        "volume": quote.volume, "spread": None if quote.spread is None else round(quote.spread, 2),
    }
    vol = implied_vol(mid, spot, contract.strike, t, call)
    out["iv"] = None if vol is None else round(vol * 100, 1)
    if vol is None or mid <= 0:
        out["note"] = "No implied volatility from this price (stale or below intrinsic value)."
        return out
    delta, theta = delta_theta(spot, contract.strike, t, vol, call)
    # Price the plan at its own levels (entry may differ from the price now), at today's volatility.
    at_entry = bs_price(entry, contract.strike, t, vol, call)
    at_stop = bs_price(stop, contract.strike, t, vol, call)
    at_target = bs_price(target, contract.strike, t, vol, call) if target is not None else None
    spread = quote.spread or 0.0
    lot = contract.lot
    fees_stop = charges(at_entry, at_stop, 1, lot) / lot
    risk = (at_entry - at_stop) + spread + fees_stop  # per unit: buy at the ask, sell at the bid
    out.update({"delta": round(delta, 3), "theta_day": round(theta * lot), "at_entry": round(at_entry, 2),
                "at_stop": round(at_stop, 2), "at_target": None if at_target is None else round(at_target, 2),
                "risk_lot": round(risk * lot), "costs_lot": round((spread + fees_stop) * lot)})
    if risk > 0:
        out["cost_r"] = round((spread + fees_stop) / risk, 2)
        if at_target is not None:
            reward = (at_target - at_entry) - spread - charges(at_entry, at_target, 1, lot) / lot
            out["rr_after_costs"] = round(reward / risk, 2)
        if risk_per_trade > 0:
            out["lots"] = int(risk_per_trade // (risk * lot))
    return out


# ----- contract lists ------------------------------------------------------------------------------
def _upstox_expiry(ms: int) -> int:
    """Upstox stamps the expiry at the end of the day (23:59:59 IST); trading stops at 15:30."""
    day = datetime.fromtimestamp(ms // 1000 + IST_OFFSET_SEC, UTC).strftime("%Y-%m-%d")
    return expiry_ts(day)


def upstox_contracts(rows: Iterable[dict[str, Any]], underlyings: set[str]) -> list[Contract]:
    out = []
    for r in rows:
        if r.get("instrument_type") not in ("CE", "PE") or r.get("underlying_symbol") not in underlyings:
            continue
        try:
            out.append(Contract(str(r["instrument_key"]), str(r["underlying_symbol"]), str(r["instrument_type"]),
                                float(r["strike_price"]), _upstox_expiry(int(r["expiry"])), int(r["lot_size"]),
                                str(r.get("trading_symbol", r["instrument_key"]))))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def kite_contracts(text: str, exchange: str, underlyings: set[str]) -> list[Contract]:
    out = []
    for r in csv.DictReader(io.StringIO(text)):
        if r.get("instrument_type") not in ("CE", "PE") or r.get("name") not in underlyings:
            continue
        try:
            out.append(Contract(f"{exchange}:{r['tradingsymbol']}", r["name"], r["instrument_type"],
                                float(r["strike"]), expiry_ts(r["expiry"]), int(float(r["lot_size"])),
                                r["tradingsymbol"]))
        except (KeyError, ValueError):
            continue
    return out


def _strike_step(spot: float) -> float:
    raw = spot * 0.004
    mag = 10 ** math.floor(math.log10(raw))
    return next(m * mag for m in (5, 2, 1) if raw >= m * mag)


def sim_contracts(underlying: str, spot: float, now: float) -> list[Contract]:
    """A practice chain: strikes around the price, expiring at the next Thursday's close."""
    step = _strike_step(spot)
    base = round(spot / step) * step
    day = ist_day(int(now))
    weekday = (day + 3) % 7  # 1970-01-01 (day 0) was a Thursday; Monday is 0
    expiry = (day + (3 - weekday) % 7) * 86400 - IST_OFFSET_SEC + EXPIRY_CLOSE_MIN * 60
    if expiry <= now:
        expiry += 7 * 86400
    lot = 75 if spot >= 10_000 else max(25, round(500_000 / spot / 25) * 25)
    out = []
    for i in range(-6, 7):
        k = round(base + i * step, 2)
        for kind in ("CE", "PE"):
            out.append(Contract(f"SIM:{underlying}{k:g}{kind}", underlying, kind, float(k), expiry, lot,
                                f"{underlying} {k:g} {kind} (practice)"))
    return out


def sim_quote(contract: Contract, spot: float, now: float, vol: float = 0.18) -> Quote:
    t = max(contract.expiry - now, MIN_T_SEC) / YEAR_SEC
    price = round(max(0.05, round(bs_price(spot, contract.strike, t, vol, contract.kind == "CE") / 0.05) * 0.05), 2)
    half = max(0.05, round(price * 0.004 / 0.05) * 0.05)
    return Quote(price, round(price - half, 2), round(price + half, 2))


# ----- broker access -------------------------------------------------------------------------------
def _depth_quote(row: dict[str, Any]) -> Quote:
    depth = row.get("depth") or {}
    buy = [d for d in depth.get("buy") or [] if d.get("price")]
    sell = [d for d in depth.get("sell") or [] if d.get("price")]
    return Quote(float(row.get("last_price") or 0), float(buy[0]["price"]) if buy else None,
                 float(sell[0]["price"]) if sell else None, float(row.get("oi") or 0),
                 float(row.get("volume") or 0))


def upstox_quotes(http: Http, token: str, keys: list[str]) -> dict[str, Quote]:
    url = f"{UPSTOX_API}/v2/market-quote/quotes?" + urllib.parse.urlencode({"instrument_key": ",".join(keys)})
    payload = get_json(http, url, {"Authorization": f"Bearer {token}", "Accept": "application/json"})
    out = {}
    for row in (payload.get("data") or {}).values():
        key = row.get("instrument_token")
        if key in keys:
            out[key] = _depth_quote(row)
    return out


def kite_quotes(http: Http, api_key: str, token: str, keys: list[str]) -> dict[str, Quote]:
    url = f"{KITE_API}/quote?" + urllib.parse.urlencode([("i", k) for k in keys])
    payload = get_json(http, url, {"X-Kite-Version": "3", "Authorization": f"token {api_key}:{token}"})
    data = payload.get("data") or {}
    return {k: _depth_quote(data[k]) for k in keys if k in data}


class OptionDesk:
    """Contract lists (loaded once a day) and short-lived quotes for one broker."""

    def __init__(self, broker: str, http: Http | None = None, api_key: str = "", token: str = "",
                 clock: Callable[[], float] = time.time) -> None:
        self.broker = broker
        self.http = http
        self.api_key = api_key
        self.token = token
        self.clock = clock
        self._contracts: dict[str, list[Contract]] = {}
        self._loaded_day = -1
        self._loaded_for: set[str] = set()
        self._quotes: dict[str, tuple[float, Quote]] = {}

    def contracts(self, underlying: str, spot: float, watched: set[str]) -> list[Contract]:
        now = self.clock()
        if self.broker == "sim":
            return sim_contracts(underlying, spot, now)
        if ist_day(int(now)) != self._loaded_day or underlying not in self._loaded_for:
            self._loaded_for = watched | {underlying}
            self._contracts = self._load(self._loaded_for)
            self._loaded_day = ist_day(int(now))
        return self._contracts.get(underlying, [])

    def _load(self, underlyings: set[str]) -> dict[str, list[Contract]]:
        assert self.http is not None
        found: list[Contract] = []
        need_bse = bool(underlyings & set(BSE_UNDERLYINGS))
        if self.broker == "upstox":
            for exchange, url in UPSTOX_MASTERS.items():
                if exchange == "BSE" and not need_bse:
                    continue
                found += upstox_contracts(json.loads(gzip.decompress(self.http.get(url))), underlyings)
        else:
            headers = {"X-Kite-Version": "3", "Authorization": f"token {self.api_key}:{self.token}"}
            for exchange in ("NFO", "BFO") if need_bse else ("NFO",):
                text = self.http.get(f"{KITE_API}/instruments/{exchange}", headers).decode()
                found += kite_contracts(text, exchange, underlyings)
        by_underlying: dict[str, list[Contract]] = {}
        for c in found:
            by_underlying.setdefault(c.underlying, []).append(c)
        return by_underlying

    def quotes(self, contracts: list[Contract], spot: float) -> dict[str, Quote]:
        now = self.clock()
        if self.broker == "sim":
            return {c.key: sim_quote(c, spot, now) for c in contracts}
        fresh: dict[str, Quote] = {}
        for c in contracts:
            hit = self._quotes.get(c.key)
            if hit is not None and now - hit[0] < QUOTE_TTL_SEC:
                fresh[c.key] = hit[1]
        missing = [c.key for c in contracts if c.key not in fresh]
        if missing:
            assert self.http is not None
            got = (upstox_quotes(self.http, self.token, missing) if self.broker == "upstox"
                   else kite_quotes(self.http, self.api_key, self.token, missing))
            for k, q in got.items():
                self._quotes[k] = (now, q)
                fresh[k] = q
        return fresh

    def plan(self, underlying: str, direction: str, spot: float, entry: float, stop: float,
             target: float | None, watched: set[str], risk_per_trade: float = 0.0,
             grade: str | None = None) -> dict[str, Any]:
        kind = "CE" if direction == "bull" else "PE"
        chain = pick(self.contracts(underlying, spot, watched), kind, spot, self.clock())
        if not chain:
            raise BrokerError(f"no {kind} options found for {underlying}")
        quotes = self.quotes(chain, spot)
        rows = [overlay(c, quotes[c.key], spot, entry, stop, target, self.clock(), risk_per_trade)
                for c in chain if c.key in quotes]
        if not rows:
            raise BrokerError(f"no quotes for {underlying} options right now")
        edge = GRADE_EDGE_R.get(grade or "")
        if edge is not None:
            for row in rows:
                if "cost_r" in row:
                    row["ev_r"] = round(edge - row["cost_r"], 2)
        return {"symbol": underlying, "kind": kind, "spot": spot, "practice": self.broker == "sim",
                "grade": grade, "edge_r": edge, "contracts": rows}


class NoPlan(ValueError):
    """The card has nothing to price right now (no zone on the bias side, or no price yet)."""


def option_inputs(engine: SymbolEngine, side: str | None = None) -> dict[str, Any]:
    """What to price, read from the card (call on the engine's thread). A stock uses its plan; an
    index, which has no plan (zone trades lost money on indices), prices a move to its nearest
    support or resistance."""
    from .insights import build_setup, stop_for

    if side is not None and side not in ("CE", "PE"):
        raise ValueError("side must be CE or PE")
    setup = build_setup(engine)
    spot = engine.last_price
    if spot is None:
        raise NoPlan(f"no price for {engine.symbol} yet")
    if setup.state == "index":
        bull = (side or ("PE" if setup.bias == "bear" else "CE")) == "CE"
        near, far = (setup.support, setup.resistance) if bull else (setup.resistance, setup.support)
        stop = stop_for(near) if near is not None else spot * (1 - INDEX_STOP_PCT / 100 * (1 if bull else -1))
        target = None
        if far is not None:
            edge = far.bottom if bull else far.top
            target = edge if (edge - spot) * (1 if bull else -1) > 0 else None
        return {"symbol": engine.symbol, "direction": "bull" if bull else "bear", "spot": spot, "entry": spot,
                "stop": stop, "target": target, "grade": None,
                "source": "index support and resistance (levels, not a tested signal)"}
    if setup.entry is None or setup.stop is None or setup.zone is None:
        raise NoPlan(f"{engine.symbol} has no plan right now ({setup.state.replace('_', ' ')})")
    return {"symbol": engine.symbol, "direction": setup.zone.direction.value, "spot": spot, "entry": setup.entry,
            "stop": setup.stop, "target": setup.targets[0] if setup.targets else None, "grade": setup.grade,
            "source": "the card's plan"}


def price_inputs(desk: OptionDesk, inputs: dict[str, Any], watched: set[str],
                 risk_per_trade: float = 0.0) -> dict[str, Any]:
    """The network half (contract list, quotes): safe to run in a worker thread."""
    plan = desk.plan(inputs["symbol"], inputs["direction"], inputs["spot"], inputs["entry"], inputs["stop"],
                     inputs["target"], watched, risk_per_trade, inputs["grade"])
    plan["levels"] = {k: inputs[k] for k in ("entry", "stop", "target", "source")}
    return plan


def option_text(plan: dict[str, Any]) -> str:
    lv = plan["levels"]
    tgt = f"{lv['target']:.2f}" if lv["target"] is not None else "none"
    head = (f"{'[Practice] ' if plan['practice'] else ''}{plan['symbol']} {plan['kind']} for {lv['source']}: "
            f"entry {lv['entry']:.2f}, stop {lv['stop']:.2f}, target {tgt}")
    lines = [head]
    for c in plan["contracts"]:
        spread = f"spread {c['spread']:.2f}" if c.get("spread") is not None else "no bid/ask"
        lines.append(f"{c['label']} · {c['expiry']}{' (EXPIRY TODAY)' if c['expiry_today'] else ''} · "
                     f"mid {c['mid']:.2f} · {spread} · lot {c['lot']}")
        if "risk_lot" in c:
            rr = f", reward/risk after costs {c['rr_after_costs']:.2f}" if "rr_after_costs" in c else ""
            lots = f", {c['lots']} lot(s) for your risk" if "lots" in c else ""
            lines.append(f"  risk ₹{c['risk_lot']:,.0f}/lot, of which costs ₹{c['costs_lot']:,.0f} "
                         f"({c['cost_r']:.2f}R){rr}{lots}; delta {c['delta']:+.2f}, IV {c['iv']:.0f}%")
        if "ev_r" in c:
            lines.append(f"  measured edge {plan['edge_r']:+.2f}R - costs {c['cost_r']:.2f}R "
                         f"= {c['ev_r']:+.2f}R per trade")
        if c.get("note"):
            lines.append(f"  {c['note']}")
    return "\n".join(lines)
