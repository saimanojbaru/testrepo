"""What a round trip costs, for the three ways to trade a stock setup, and what is left of the edge.

The backtest measures setups on the stock price, in R (multiples of the stop distance). Trading one
costs statutory charges, brokerage and the bid-ask spread. In basis points (bps) of the position's
value, those costs set against the plan's stop distance give the cost in R:

    cost in R = round-trip cost in bps / stop distance in bps

Statutory rates, NSE, intraday (FY2025-26; budgets change them, so check your broker's calculator):

=================  ===========  ==========  ================
                   STT, sell    exchange    stamp duty, buy
=================  ===========  ==========  ================
cash (intraday)    0.025%       0.00297%    0.003%
futures            0.02%        0.00173%    0.002%
options (premium)  0.1%         0.03503%    0.003%
=================  ===========  ==========  ================

plus SEBI's fee (0.0001%), GST at 18% on brokerage, exchange and SEBI fees, and brokerage of ₹20 an
order (for cash, 0.03% when that is lower). The spread is paid once per round trip: half going in,
half coming out. Options are priced contract by contract in ``obscan.options``; this module covers
cash and futures, whose costs are a fixed share of the position.

From 1 April 2026 (Finance Act 2026; NSE circular FATAX73524) STT on a futures sale is 0.05% and on an
option sale 0.15% of the premium; cash is unchanged. ``RATES_FROM_APR_2026`` has them. So far only the
shadow bucket prices with them: moving the zone alerts, the option overlay, the journal and the news
tracker changes the zone side's costs, which is the owner's decision (README, 0.21.1).

Futures pay one more tick per fill (``slippage_bps``). The plan is judged on the stock's price, and a
future does not fill at exactly the level the stock touched: the assumption is that the future moves
with the stock for the minutes a trade lasts (the basis holds), less a tick each way. Nothing else
beyond the quoted spread is modelled: a stop that fills several ticks through in a fast market costs
more than these numbers say, for every instrument.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .evidence import edge_of

BROKERAGE_PER_ORDER = 20.0
CASH_BROKERAGE_PCT = 0.0003
SEBI_FEE = 0.000001
GST = 0.18
INSTRUMENTS = ("options", "futures", "cash")
# A liquid F&O stock trades one or two ticks wide: about 1 bp in cash and in the near-month future.
TYPICAL_SPREAD_BPS = 1.0
DEFAULT_FUTURES_VALUE = 1_000_000.0  # one lot's value when the contract list is not loaded
# NSE's price bands for the tick of a stock and its futures: (price below, tick in rupees). Checked against
# the exchange's contract list: 98 of 99 stock futures had the band's tick at their last price in the data.
TICK_BANDS = ((250.0, 0.01), (1_000.0, 0.05), (5_000.0, 0.10), (10_000.0, 0.50), (20_000.0, 1.00))
TOP_TICK = 5.00
FUTURES_SLIPPAGE_TICKS = 1  # per fill, beyond the quoted spread


@dataclass(frozen=True, slots=True)
class Rates:
    stt_sell: float
    exchange: float
    stamp_buy: float


RATES = {
    "cash": Rates(0.00025, 0.0000297, 0.00003),
    "futures": Rates(0.0002, 0.0000173, 0.00002),
    "options": Rates(0.001, 0.0003503, 0.00003),
}
RATES_FROM_APR_2026 = {**RATES, "futures": Rates(0.0005, 0.0000173, 0.00002),
                       "options": Rates(0.0015, 0.0003503, 0.00003)}


def charges(instrument: str, buy_value: float, sell_value: float, table: Mapping[str, Rates] = RATES) -> float:
    """Rupees of statutory charges and brokerage for one buy order and one sell order, at ``table``'s rates.

    For options the values are premium turnover (premium x quantity)."""
    rates = table[instrument]
    if instrument == "cash":
        brokerage = (min(BROKERAGE_PER_ORDER, CASH_BROKERAGE_PCT * buy_value)
                     + min(BROKERAGE_PER_ORDER, CASH_BROKERAGE_PCT * sell_value))
    else:
        brokerage = 2 * BROKERAGE_PER_ORDER
    turnover = buy_value + sell_value
    exchange = rates.exchange * turnover
    sebi = SEBI_FEE * turnover
    return (brokerage + exchange + sebi + GST * (brokerage + exchange + sebi)
            + rates.stt_sell * sell_value + rates.stamp_buy * buy_value)


def round_trip_bps(instrument: str, value: float, spread_bps: float = TYPICAL_SPREAD_BPS) -> float:
    """Charges plus the spread, in bps of a position worth ``value`` rupees (cash or futures)."""
    if instrument not in ("cash", "futures"):
        raise ValueError("round_trip_bps covers cash and futures; options are priced per contract")
    if value <= 0:
        raise ValueError("position value must be positive")
    return charges(instrument, value, value) / value * 1e4 + spread_bps


def tick_size(price: float) -> float:
    """The exchange's tick, in rupees, for a stock (and its futures) at ``price``."""
    for below, tick in TICK_BANDS:
        if price < below:
            return tick
    return TOP_TICK


def slippage_bps(instrument: str, price: float) -> float:
    """Futures only: ``FUTURES_SLIPPAGE_TICKS`` per fill, going in and coming out, in bps at ``price``."""
    if instrument != "futures" or price <= 0:
        return 0.0
    return 2 * FUTURES_SLIPPAGE_TICKS * tick_size(price) / price * 1e4


def stop_bps(entry: float, stop: float) -> float:
    return abs(entry - stop) / entry * 1e4 if entry > 0 else 0.0


def after_costs(grade: str | None, entry: float, stop: float, value: float,
                option: dict[str, Any] | None = None) -> dict[str, Any]:
    """The grade's measured edge less this plan's costs, per instrument, in R of the plan.

    Futures and cash use the formulas above at a typical one-tick spread (futures plus a tick a fill
    at the plan's entry price); options use the priced contract (``option``: an ``obscan.options``
    overlay row) when there is one. Every number except the grade's edge is an estimate."""
    edge = edge_of(grade)
    risk = stop_bps(entry, stop)
    out: dict[str, Any] = {"edge_r": edge, "stop_bps": round(risk, 1), "rows": {}}
    if edge is None or risk <= 0:
        return out
    for instrument in ("futures", "cash"):
        bps = round_trip_bps(instrument, _position(instrument, value)) + slippage_bps(instrument, entry)
        cost = bps / risk
        basis = "formula, typical spread, a tick a fill" if instrument == "futures" else "formula, typical spread"
        out["rows"][instrument] = {"cost_bps": round(bps, 2), "cost_r": round(cost, 3),
                                   "net_r": round(edge - cost, 3), "basis": basis}
    if option and option.get("cost_r") is not None:
        cost = float(option["cost_r"])
        out["rows"]["options"] = {"cost_r": round(cost, 3), "net_r": round(edge - cost, 3),
                                  "basis": "live quote" if not option.get("practice") else "practice quote",
                                  "contract": option.get("label")}
    return out


def break_even_stop_bps(grade: str | None, instrument: str, value: float) -> float | None:
    """The narrowest stop (in bps) at which the grade's edge still covers the round trip (charges and the
    spread; a futures trade's tick a fill adds about 1 bp more on most stocks)."""
    edge = edge_of(grade)
    if not edge or edge <= 0 or instrument not in ("cash", "futures"):
        return None
    return round(round_trip_bps(instrument, _position(instrument, value)) / edge, 1)


def instrument_cost_bps(instrument: str, value: float) -> float:
    """The round trip's charges and spread, in bps, that a futures or cash trade at your size pays. A
    futures trade also pays ``slippage_bps`` at its own price, which ``after_costs`` and the forward
    test add trade by trade. Options return 0: they are costed per contract, from quotes, in the
    option results themselves."""
    if instrument not in ("cash", "futures"):
        return 0.0
    return round(round_trip_bps(instrument, _position(instrument, value)), 2)


def _position(instrument: str, value: float) -> float:
    """Cash trades are costed at your size; a futures trade is at least one lot."""
    return value if instrument == "cash" else max(value, DEFAULT_FUTURES_VALUE)
