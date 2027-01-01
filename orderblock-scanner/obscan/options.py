"""The plan in option terms: which contract, what it costs, and what the stop and target mean.

For a stock or index plan the overlay picks the nearest expiry's in-the-money, at-the-money and
next out-of-the-money call (bull) or put (bear), reads each quote (bid, ask, last, open interest),
backs out the implied volatility from the mid price, and reprices the option with Black-Scholes
at the plan's stop and target, at the same volatility and time. That gives, per lot:

* the premium, the bid-ask spread and a liquidity flag (no two-sided quote, or a spread wider than
  the user's limit, marks a contract thin);
* the loss if the underlying reaches the stop (``risk_lot``: buy at the ask, sell at the bid, plus
  charges) and the gain if it reaches the target;
* ``cost_r``: the spread and charges as a share of the option's move between entry and stop, which
  is the plan's 1R in option terms, so ``ev_r = edge - cost_r`` compares like with like;
* ``vol_point_r``: what one point of implied volatility is worth in that same R. With intraday
  stops it is often more than half an R, so a small change in volatility can outweigh the setup;
* delta, gamma (delta's change for a 1% move), theta per day, and lots for the user's risk.

On expiry day the plan also carries the strike with the most open interest near the price (where
expiring options tend to pin), because gamma there is extreme.

These are estimates from one moment, not quotes for execution: volatility is held fixed, the
path to the stop or target is ignored, dividends are ignored and the rate is a constant. The
replay of every grade-A alert along its real path (README, "Options") is the measured check.
Contract lists come from the broker's instrument master; quotes from its REST API (the option-chain recorder's
and the shadow bucket's live asks can also come from the option stream, ``feeds/optionstream.py``, while it is
live; a plan's quotes never do).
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
from typing import TYPE_CHECKING, Any, Protocol

from .costs import charges as _charges
from .evidence import GRADE_EDGE_R
from .net import BrokerError, Http, get_json
from .sectors import is_index
from .timeutil import IST_OFFSET_SEC, ist_day

if TYPE_CHECKING:
    from .engine import SymbolEngine

RATE = 0.065                  # annual risk-free rate used for pricing
YEAR_SEC = 365 * 86400
MIN_T_SEC = 1800              # never price with less than half an hour to expiry
QUOTE_TTL_SEC = 5.0
MAX_SPREAD_PCT = 2.0          # default liquidity limit: a wider spread (% of mid) marks a contract thin
PIN_STRIKES = 3               # expiry day: strikes either side of the money to read open interest from
EXPIRY_CLOSE_MIN = 15 * 60 + 30
UPSTOX_API = "https://api.upstox.com"
KITE_API = "https://api.kite.trade"
UPSTOX_MASTERS = {"NSE": "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz",
                  "BSE": "https://assets.upstox.com/market-quote/instruments/exchange/BSE.json.gz"}
BSE_UNDERLYINGS = ("SENSEX", "BANKEX")
# Practice chains: exchange lot sizes (Dec 2026) and expiry rules. NSE expires on Tuesdays (NIFTY
# weekly, the rest monthly on the last Tuesday), BSE on Thursdays (SENSEX weekly, BANKEX monthly).
INDEX_LOTS = {"NIFTY": 65, "BANKNIFTY": 30, "FINNIFTY": 60, "MIDCPNIFTY": 120, "SENSEX": 20, "BANKEX": 30}
WEEKLY = ("NIFTY", "SENSEX")
THURSDAY, TUESDAY = 3, 1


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
    ltt: int | None = None  # the last trade's time, epoch seconds (None: the broker did not say)
    bid_qty: float = 0.0    # quantity at the best bid and the best ask, in units, as the broker reports them
    ask_qty: float = 0.0
    src: str = "request"    # where it came from: "request" (a quote request) or "stream" (the option stream)
    bid_qty5: float = 0.0   # quantity on the best five bids and the best five offers, summed (0: the broker sent
    ask_qty5: float = 0.0   # no book); the recorder writes them so the book's lean can be studied later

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


def gamma_vega(spot: float, strike: float, t: float, vol: float) -> tuple[float, float]:
    """Gamma (per rupee of the underlying) and vega (rupees per one point of volatility)."""
    d1 = (math.log(spot / strike) + (RATE + vol * vol / 2) * t) / (vol * math.sqrt(t))
    return _pdf(d1) / (spot * vol * math.sqrt(t)), spot * _pdf(d1) * math.sqrt(t) / 100


def charges(buy: float, sell: float, lots: int, lot: int) -> float:
    """Round-trip charges in rupees for buying and selling ``lots`` lots at these premiums
    (the statutory rates and brokerage in ``obscan.costs``)."""
    qty = lots * lot
    return _charges("options", buy * qty, sell * qty)


# ----- choosing contracts --------------------------------------------------------------------------
def expiry_ts(day: str) -> int:
    """'2026-12-29' -> epoch seconds at 15:30 IST that day."""
    d = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC)
    return int(d.timestamp()) - IST_OFFSET_SEC + EXPIRY_CLOSE_MIN * 60


def pick(contracts: Iterable[Contract], kind: str, spot: float, now: float, n_otm: int = 1,
         n_itm: int = 0) -> list[Contract]:
    """The nearest live expiry's ATM strike, then the next ``n_otm`` out of the money, then
    ``n_itm`` in the money, for one side."""
    side = [c for c in contracts if c.kind == kind and c.expiry > now]
    if not side or spot <= 0:
        return []
    expiry = min(c.expiry for c in side)
    chain = sorted((c for c in side if c.expiry == expiry), key=lambda c: c.strike)
    atm = min(range(len(chain)), key=lambda i: abs(chain[i].strike - spot))
    step = 1 if kind == "CE" else -1  # out of the money: higher strikes for calls, lower for puts
    picked = [chain[atm]]
    for i in (*range(1, n_otm + 1), *range(-1, -n_itm - 1, -1)):
        j = atm + step * i
        if 0 <= j < len(chain):
            picked.append(chain[j])
    return picked


def moneyness(contract: Contract, spot: float) -> str:
    if spot <= 0 or abs(contract.strike - spot) <= _strike_step(spot) / 2:
        return "ATM"
    itm = contract.strike < spot if contract.kind == "CE" else contract.strike > spot
    return "ITM" if itm else "OTM"


def overlay(contract: Contract, quote: Quote, spot: float, entry: float, stop: float, target: float | None,
            now: float, risk_per_trade: float = 0.0, max_spread_pct: float = MAX_SPREAD_PCT) -> dict[str, Any]:
    call = contract.kind == "CE"
    t = max(contract.expiry - now, MIN_T_SEC) / YEAR_SEC
    mid = quote.mid
    spread_pct = None if quote.spread is None or mid <= 0 else round(quote.spread / mid * 100, 2)
    out: dict[str, Any] = {
        "key": contract.key, "label": contract.label, "kind": contract.kind, "strike": contract.strike,
        "moneyness": moneyness(contract, spot), "expiry_ts": contract.expiry,
        "expiry": datetime.fromtimestamp(contract.expiry + IST_OFFSET_SEC, UTC).strftime("%d %b"),
        "expiry_today": ist_day(contract.expiry) == ist_day(int(now)), "lot": contract.lot,
        "ltp": quote.ltp, "bid": quote.bid, "ask": quote.ask, "mid": round(mid, 2), "oi": quote.oi,
        "volume": quote.volume, "spread": None if quote.spread is None else round(quote.spread, 2),
        "spread_pct": spread_pct, "estimate": True,
    }
    out.update(liquidity_flag(quote, spread_pct, max_spread_pct))
    vol = implied_vol(mid, spot, contract.strike, t, call)
    out["iv"] = None if vol is None else round(vol * 100, 1)
    if vol is None or mid <= 0:
        out["note"] = "No implied volatility from this price (stale or below intrinsic value)."
        return out
    delta, theta = delta_theta(spot, contract.strike, t, vol, call)
    gamma, vega = gamma_vega(spot, contract.strike, t, vol)
    # Price the plan at its own levels (entry may differ from the price now), at today's volatility.
    at_entry = bs_price(entry, contract.strike, t, vol, call)
    at_stop = bs_price(stop, contract.strike, t, vol, call)
    at_target = bs_price(target, contract.strike, t, vol, call) if target is not None else None
    spread = quote.spread or 0.0
    lot = contract.lot
    fees_stop = charges(at_entry, at_stop, 1, lot) / lot
    gross = at_entry - at_stop          # the plan's 1R in option terms, before costs
    risk = gross + spread + fees_stop   # per unit: buy at the ask, sell at the bid, plus charges
    out.update({"delta": round(delta, 3), "gamma_1pct": round(gamma * spot * 0.01, 3),
                "theta_day": round(theta * lot), "vega_lot": round(vega * lot),
                "at_entry": round(at_entry, 2), "at_stop": round(at_stop, 2),
                "at_target": None if at_target is None else round(at_target, 2),
                "risk_lot": round(risk * lot), "costs_lot": round((spread + fees_stop) * lot)})
    if gross > 0:
        out["cost_r"] = round((spread + fees_stop) / gross, 2)
        out["vol_point_r"] = round(vega / gross, 2)
        if at_target is not None:
            reward = (at_target - at_entry) - spread - charges(at_entry, at_target, 1, lot) / lot
            out["rr_after_costs"] = round(reward / risk, 2)
        if risk_per_trade > 0:
            out["lots"] = int(risk_per_trade // (risk * lot))
    return out


def liquidity_flag(quote: Quote, spread_pct: float | None, max_spread_pct: float) -> dict[str, Any]:
    """Thin when there is no two-sided quote or the spread (% of mid) is wider than the user's limit."""
    if quote.bid is None or quote.ask is None or quote.spread is None:
        return {"liquidity": "thin", "liquidity_why": "no two-sided quote"}
    if spread_pct is not None and spread_pct > max_spread_pct:
        why = f"spread {spread_pct:.1f}% of the price (limit {max_spread_pct:g}%)"
        return {"liquidity": "thin", "liquidity_why": why}
    return {"liquidity": "ok", "liquidity_why": ""}


def choose_row(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The contract an alert carries and the journal follows: at the money when it trades properly
    (what the replay measured; it did no worse than 2% in the money), otherwise the cheapest liquid one."""
    priced = [r for r in rows if r.get("cost_r") is not None]
    liquid = [r for r in priced if r.get("liquidity") == "ok"]
    atm = next((r for r in liquid if r.get("moneyness") == "ATM"), None)
    if atm is not None:
        return atm
    pool = liquid or priced
    return min(pool, key=lambda r: r["cost_r"]) if pool else None


def pin_of(chain: list[Contract], quotes: dict[str, Quote], spot: float) -> dict[str, Any] | None:
    """Expiry day: the strike near the price with the most open interest (calls and puts together)."""
    oi: dict[float, float] = {}
    for c in chain:
        q = quotes.get(c.key)
        if q is not None and q.oi:
            oi[c.strike] = oi.get(c.strike, 0.0) + q.oi
    total = sum(oi.values())
    if not total or spot <= 0:
        return None
    strike = max(oi, key=lambda k: oi[k])
    return {"strike": strike, "distance_pct": round((strike - spot) / spot * 100, 2),
            "oi_share": round(oi[strike] / total, 2)}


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


def kite_contracts(text: str, exchange: str, underlyings: set[str],
                   tokens: dict[str, int] | None = None) -> list[Contract]:
    """Option contracts of ``underlyings`` in a Kite instruments CSV; ``tokens`` gets each one's instrument token
    (the option stream subscribes by token)."""
    out = []
    for r in csv.DictReader(io.StringIO(text)):
        if r.get("instrument_type") not in ("CE", "PE") or r.get("name") not in underlyings:
            continue
        try:
            contract = Contract(f"{exchange}:{r['tradingsymbol']}", r["name"], r["instrument_type"],
                                float(r["strike"]), expiry_ts(r["expiry"]), int(float(r["lot_size"])),
                                r["tradingsymbol"])
        except (KeyError, ValueError):
            continue
        out.append(contract)
        if tokens is not None and str(r.get("instrument_token") or "").isdigit():
            tokens[contract.key] = int(r["instrument_token"])
    return out


def _strike_step(spot: float) -> float:
    raw = spot * 0.004
    mag = 10 ** math.floor(math.log10(raw))
    return next(m * mag for m in (5, 2, 1) if raw >= m * mag)


def _expiry_day(day: int, weekday: int, weekly: bool) -> int:
    """The first expiry on or after IST ``day``: the next ``weekday``, or the month's last one."""
    if weekly:
        return day + (weekday - (day + 3) % 7) % 7  # 1970-01-01 (day 0) was a Thursday
    for month_offset in range(3):
        start = datetime.fromtimestamp(day * 86400, UTC).replace(day=1)
        month = (start.month - 1 + month_offset) % 12 + 1
        year = start.year + (start.month - 1 + month_offset) // 12
        nxt = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=UTC)
        last = int(nxt.timestamp()) // 86400 - 1
        last -= ((last + 3) % 7 - weekday) % 7
        if last >= day:
            return last
    raise ValueError("no expiry found")  # pragma: no cover - three months always contain one


def sim_contracts(underlying: str, spot: float, now: float) -> list[Contract]:
    """A practice chain on the exchange's real schedule (holidays aside): strikes around the price,
    the exchange lot for indices and about Rs 5 lakh of stock for stocks."""
    step = _strike_step(spot)
    base = round(spot / step) * step
    weekday = THURSDAY if underlying in BSE_UNDERLYINGS else TUESDAY
    weekly = underlying in WEEKLY
    day = ist_day(int(now))
    expiry_day = _expiry_day(day, weekday, weekly)
    expiry = expiry_day * 86400 - IST_OFFSET_SEC + EXPIRY_CLOSE_MIN * 60
    if expiry <= now:
        expiry_day = _expiry_day(expiry_day + 1, weekday, weekly)
        expiry = expiry_day * 86400 - IST_OFFSET_SEC + EXPIRY_CLOSE_MIN * 60
    lot = INDEX_LOTS.get(underlying) or max(25, round(500_000 / spot / 25) * 25)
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
    return Quote(price, round(price - half, 2), round(price + half, 2), sim_oi(contract, spot), ltt=int(now))


SIM_OI = 2_000_000  # practice open interest at the money, in units


def sim_oi(contract: Contract, spot: float) -> float:
    """Practice open interest: highest near the money, heavier out of the money (where writers sell) and
    on round strikes. A made-up shape so the practice screens have something to show; never real."""
    step = _strike_step(spot)
    away = (contract.strike - spot) / step
    out_of_money = away >= 0 if contract.kind == "CE" else away <= 0
    round_strike = abs(contract.strike / (4 * step) - round(contract.strike / (4 * step))) < 1e-9
    size = SIM_OI * math.exp(-((away / 7) ** 2)) * (1.0 if out_of_money else 0.45) * (1.6 if round_strike else 1.0)
    return float(round(size / contract.lot) * contract.lot)


# ----- broker access -------------------------------------------------------------------------------
def trade_time(value: Any) -> int | None:
    """A quote's last-trade time as epoch seconds: Upstox sends epoch milliseconds (as text), Kite the Indian time as
    "YYYY-MM-DD HH:MM:SS". None when it is missing or unreadable."""
    text = str(value or "").strip()
    if text.isdigit():
        number = int(text)
        return number // 1000 if number > 10**11 else number
    try:
        local = datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        return None
    return int(local.timestamp()) - IST_OFFSET_SEC


def _depth_quote(row: dict[str, Any]) -> Quote:
    depth = row.get("depth") or {}
    buy = [d for d in depth.get("buy") or [] if d.get("price")]
    sell = [d for d in depth.get("sell") or [] if d.get("price")]
    return Quote(float(row.get("last_price") or 0), float(buy[0]["price"]) if buy else None,
                 float(sell[0]["price"]) if sell else None, float(row.get("oi") or 0),
                 float(row.get("volume") or 0), trade_time(row.get("last_trade_time")),
                 bid_qty=float(buy[0].get("quantity") or 0) if buy else 0.0,
                 ask_qty=float(sell[0].get("quantity") or 0) if sell else 0.0,
                 bid_qty5=sum(float(d.get("quantity") or 0) for d in buy[:5]),
                 ask_qty5=sum(float(d.get("quantity") or 0) for d in sell[:5]))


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


class QuoteStream(Protocol):
    """What the desk asks of the option stream (``feeds/optionstream.OptionStream``)."""

    def want(self, keys: Iterable[str]) -> None: ...
    def quotes(self, keys: Iterable[str]) -> dict[str, Quote]: ...
    def count(self, streamed: int, requested: int) -> None: ...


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
        self._tokens: dict[str, int] = {}  # Kite instrument tokens by contract key, from the day's list
        self.stream: QuoteStream | None = None  # the option stream, for live asks (the controller sets it)

    def token_of(self, key: str) -> int | None:
        return self._tokens.get(key)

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
            tokens: dict[str, int] = {}
            for exchange in ("NFO", "BFO") if need_bse else ("NFO",):
                text = self.http.get(f"{KITE_API}/instruments/{exchange}", headers).decode()
                found += kite_contracts(text, exchange, underlyings, tokens)
            self._tokens = tokens
        by_underlying: dict[str, list[Contract]] = {}
        for c in found:
            by_underlying.setdefault(c.underlying, []).append(c)
        return by_underlying

    def quotes(self, contracts: list[Contract], spot: float, live: bool = False) -> dict[str, Quote]:
        """Quotes by contract key. Up to ``QUOTE_TTL_SEC`` old from the cache, or all asked of the broker now
        (``live``: the recorder's snapshots and the shadow bucket's fills, which must be the quote at that moment).
        A live ask takes what the option stream has while it is live and asks the broker for the rest; stream quotes
        are not cached, so a plan's quotes are always the broker's answer to a request."""
        now = self.clock()
        if self.broker == "sim":
            return {c.key: sim_quote(c, spot, now) for c in contracts}
        fresh: dict[str, Quote] = {}
        stream = self.stream if live else None
        if stream is not None:
            keys = [c.key for c in contracts]
            stream.want(keys)
            fresh.update(stream.quotes(keys))
        streamed = len(fresh)
        for c in contracts:
            hit = None if live else self._quotes.get(c.key)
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
        if stream is not None:
            stream.count(streamed, len(missing))
        return fresh

    def plan(self, underlying: str, direction: str, spot: float, entry: float, stop: float,
             target: float | None, watched: set[str], risk_per_trade: float = 0.0,
             grade: str | None = None, max_spread_pct: float = MAX_SPREAD_PCT) -> dict[str, Any]:
        kind = "CE" if direction == "bull" else "PE"
        now = self.clock()
        contracts = self.contracts(underlying, spot, watched)
        chain = pick(contracts, kind, spot, now, n_otm=1, n_itm=1)
        if not chain:
            raise BrokerError(f"no {kind} options found for {underlying}")
        expiry_today = ist_day(chain[0].expiry) == ist_day(int(now))
        near = _near_strikes(contracts, chain[0], PIN_STRIKES) if expiry_today else []
        quotes = self.quotes(list({c.key: c for c in (*chain, *near)}.values()), spot)
        rows = [overlay(c, quotes[c.key], spot, entry, stop, target, now, risk_per_trade, max_spread_pct)
                for c in chain if c.key in quotes]
        if not rows:
            raise BrokerError(f"no quotes for {underlying} options right now")
        edge = GRADE_EDGE_R.get(grade or "")
        if edge is not None:
            for row in rows:
                if "cost_r" in row:
                    row["ev_r"] = round(edge - row["cost_r"], 2)
        rows.sort(key=lambda r: ("ATM", "ITM", "OTM").index(r["moneyness"]))
        chosen = choose_row(rows)
        return {"symbol": underlying, "kind": kind, "spot": spot, "practice": self.broker == "sim",
                "grade": grade, "edge_r": edge, "contracts": rows, "chosen": chosen["key"] if chosen else None,
                "pin": pin_of(near, quotes, spot) if expiry_today else None, "priced_at": int(now),
                "estimate": "Black-Scholes at the current implied volatility, held fixed; one moment, not the path"}


def _near_strikes(contracts: list[Contract], atm: Contract, n: int) -> list[Contract]:
    """Calls and puts of ``atm``'s expiry within ``n`` strikes of it (for open interest on expiry day)."""
    same = [c for c in contracts if c.expiry == atm.expiry]
    strikes = sorted({c.strike for c in same})
    if atm.strike not in strikes:
        return []
    i = strikes.index(atm.strike)
    keep = set(strikes[max(0, i - n):i + n + 1])
    return [c for c in same if c.strike in keep]


def summary(plan: dict[str, Any]) -> dict[str, Any] | None:
    """The chosen contract of a priced plan in a few fields (tiles, alerts, the journal)."""
    row = next((r for r in plan.get("contracts", []) if r["key"] == plan.get("chosen")), None)
    if row is None:
        return None
    keys = ("key", "label", "kind", "strike", "expiry", "expiry_ts", "expiry_today", "lot", "bid", "ask", "mid",
            "spread_pct", "liquidity", "liquidity_why", "iv", "cost_r", "vol_point_r", "ev_r", "risk_lot",
            "delta", "gamma_1pct", "theta_day", "vega_lot", "moneyness", "at_entry", "at_stop", "at_target")
    out = {k: row.get(k) for k in keys}
    out.update({"practice": plan.get("practice", False), "pin": plan.get("pin"),
                "priced_at": plan.get("priced_at"), "estimate": True})
    return out


def quote_iv(option: dict[str, Any], quote: dict[str, Any], spot: float, now: float) -> float | None:
    """Implied volatility, in %, of a quote for the contract in ``option`` (a ``summary``): from the bid-ask mid,
    or the last price when the quote is one-sided. None when the price is below the option's intrinsic value."""
    bid, ask, ltp = quote.get("bid"), quote.get("ask"), quote.get("ltp")
    mid = (bid + ask) / 2 if bid and ask and ask >= bid else ltp
    if not mid or spot <= 0 or option.get("strike") is None or option.get("expiry_ts") is None:
        return None
    t = max(int(option["expiry_ts"]) - now, MIN_T_SEC) / YEAR_SEC
    vol = implied_vol(float(mid), spot, float(option["strike"]), t, option.get("kind") == "CE")
    return None if vol is None else round(vol * 100, 1)


def monthly_expiry_today(ts: int) -> bool:
    """Whether ``ts`` falls on the stock options' monthly expiry by the calendar rule (the month's last Tuesday;
    an exchange holiday moves the real one a day earlier, which only a contract's own expiry shows)."""
    day = ist_day(ts)
    return _expiry_day(day, TUESDAY, weekly=False) == day


class NoPlan(ValueError):
    """The card has nothing to price right now (no zone on the bias side, or no price yet)."""


INDEX_LEVELS = ("{symbol} is an index: levels, not a plan. On all six indices zone trades did 0.06R a trade worse "
                "than random ones (before costs), so nothing is priced as a trade; its option levels (open interest, "
                "walls, max pain, the straddle) are on the Flow tab and in /chain.")


def option_inputs(engine: SymbolEngine) -> dict[str, Any]:
    """What to price, read from the card (call on the engine's thread): the stock's plan. An index has
    none (F-76): its option block shows levels instead (``obscan.chain``)."""
    from .insights import build_setup

    if is_index(engine.symbol):
        raise NoPlan(INDEX_LEVELS.format(symbol=engine.symbol))
    setup = build_setup(engine)
    spot = engine.last_price
    if spot is None:
        raise NoPlan(f"no price for {engine.symbol} yet")
    if setup.entry is None or setup.stop is None or setup.zone is None:
        raise NoPlan(f"{engine.symbol} has no plan right now ({setup.state.replace('_', ' ')})")
    return {"symbol": engine.symbol, "direction": setup.zone.direction.value, "spot": spot, "entry": setup.entry,
            "stop": setup.stop, "target": setup.target, "grade": setup.grade,
            "source": "the card's plan"}


def price_inputs(desk: OptionDesk, inputs: dict[str, Any], watched: set[str],
                 risk_per_trade: float = 0.0, max_spread_pct: float = MAX_SPREAD_PCT) -> dict[str, Any]:
    """The network half (contract list, quotes): safe to run in a worker thread."""
    plan = desk.plan(inputs["symbol"], inputs["direction"], inputs["spot"], inputs["entry"], inputs["stop"],
                     inputs["target"], watched, risk_per_trade, inputs["grade"], max_spread_pct)
    plan["levels"] = {k: inputs[k] for k in ("entry", "stop", "target", "source")}
    return plan


# On a monthly expiry day a quarter of grade-A trades were still open at the 15:25 square-off in the replay.
DELIVERY_NOTE = ("A stock option held to the close settles by delivery of the shares: close it before 15:25.")


def option_text(plan: dict[str, Any]) -> str:
    lv = plan["levels"]
    tgt = f"{lv['target']:.2f}" if lv["target"] is not None else "none"
    head = (f"{'[Practice] ' if plan['practice'] else ''}{plan['symbol']} {plan['kind']} for {lv['source']}: "
            f"entry {lv['entry']:.2f}, stop {lv['stop']:.2f}, target {tgt}")
    lines = [head, "Estimates at today's volatility, not quotes for execution."]
    pin = plan.get("pin")
    if pin:
        lines.append(f"EXPIRY TODAY: most open interest at {pin['strike']:g} ({pin['distance_pct']:+.2f}% away); "
                     "gamma is extreme, small moves swing these numbers.")
    if any(c.get("expiry_today") for c in plan["contracts"]) and not is_index(plan["symbol"]):
        lines.append(DELIVERY_NOTE)
    for c in plan["contracts"]:
        spread = f"spread {c['spread']:.2f}" if c.get("spread") is not None else "no bid/ask"
        chosen = " (followed by the journal)" if c.get("key") and c.get("key") == plan.get("chosen") else ""
        today = " (EXPIRY TODAY)" if c["expiry_today"] else ""
        lines.append(f"{c['label']}{chosen} · {c.get('moneyness', '?')} · {c['expiry']}{today} · "
                     f"mid {c['mid']:.2f} · {spread} · lot {c['lot']}")
        if c.get("liquidity") == "thin":
            lines.append(f"  thin: {c['liquidity_why']}")
        if "risk_lot" in c:
            rr = f", reward/risk after costs {c['rr_after_costs']:.2f}" if "rr_after_costs" in c else ""
            lots = f", {c['lots']} lot(s) for your risk" if "lots" in c else ""
            lines.append(f"  risk ₹{c['risk_lot']:,.0f}/lot, of which costs ₹{c['costs_lot']:,.0f} "
                         f"({c['cost_r']:.2f}R){rr}{lots}; delta {c['delta']:+.2f}, IV {c['iv']:.0f}%")
            if c.get("vol_point_r") is not None:
                lines.append(f"  1 point of IV moves this trade by {c['vol_point_r']:.2f}R")
        if "ev_r" in c:
            lines.append(f"  measured edge {plan['edge_r']:+.2f}R - costs {c['cost_r']:.2f}R "
                         f"= {c['ev_r']:+.2f}R per trade (estimate)")
        if c.get("note"):
            lines.append(f"  {c['note']}")
    return "\n".join(lines)
