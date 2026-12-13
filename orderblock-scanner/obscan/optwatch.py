"""Keeps an option price on the plans about to matter, and follows each plan alert's option.

Every ``WATCH_SEC`` the runtime asks for the plans in their entry zone or approaching it (at most
``MAX_WATCH`` stocks, nearest first) to be priced in a worker thread. The cached summary of the
contract an alert would carry (at the money when it trades properly) rides on tiles and plan
alerts, so the card's cost line and the alert's tier use a real quote rather than a guess.

After a plan alert the watch reads the chosen contract's quote again (``option_entry``: what an
order would have paid moments later). When the plan tracker closes the plan, it reads the bid
(``option_outcome``: what selling would have fetched). That is the option result the forward
test in ``obscan.protocol`` judges.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from .net import BrokerError
from .options import Contract, OptionDesk, price_inputs, summary

log = logging.getLogger(__name__)
WATCH_SEC = 30.0
MAX_WATCH = 8
FRESH_SEC = 120.0  # an older price is not put on an alert
WATCH_STATES = ("in_zone", "approaching")


class OptionWatch:
    def __init__(self, desk: OptionDesk, risk_per_trade: float = 0.0, max_spread_pct: float = 2.0,
                 clock: Callable[[], float] = time.time) -> None:
        self.desk = desk
        self.risk_per_trade = risk_per_trade
        self.max_spread_pct = max_spread_pct
        self.clock = clock
        self.cache: dict[str, dict[str, Any]] = {}   # symbol -> summary of the contract its alert would carry
        self.errors: dict[str, str] = {}

    @property
    def practice(self) -> bool:
        return self.desk.broker == "sim"

    @staticmethod
    def candidates(setups: dict[str, Any], is_index: Callable[[str], bool]) -> list[str]:
        """Stocks whose plan is in or near its entry zone, nearest first."""
        rows = []
        for symbol, s in setups.items():
            if s.state in WATCH_STATES and s.entry is not None and s.stop is not None and not is_index(symbol):
                rows.append((s.distance_pct or 0.0, symbol))
        return [symbol for _, symbol in sorted(rows)[:MAX_WATCH]]

    def price_many(self, inputs: list[dict[str, Any]], watched: set[str]) -> None:
        """The network half: run in a worker thread. One failing symbol does not stop the rest."""
        for item in inputs:
            symbol = item["symbol"]
            try:
                plan = price_inputs(self.desk, item, watched, self.risk_per_trade, self.max_spread_pct)
            except (BrokerError, OSError, ValueError, KeyError) as exc:
                self.errors[symbol] = str(exc)
                continue
            chosen = summary(plan)
            if chosen is not None:
                self.cache[symbol] = {**chosen, "direction": item["direction"], "at": self.clock()}
                self.errors.pop(symbol, None)

    def cached(self, symbol: str, direction: str | None) -> dict[str, Any] | None:
        row = self.cache.get(symbol)
        if row is None or row.get("direction") != direction or self.clock() - row["at"] > FRESH_SEC:
            return None
        return {k: v for k, v in row.items() if k != "at"}

    def quote(self, option: dict[str, Any], symbol: str, spot: float) -> dict[str, Any] | None:
        """A fresh quote for the contract an alert carried (worker thread)."""
        contract = Contract(str(option["key"]), symbol, str(option["kind"]), float(option["strike"]),
                            int(option["expiry_ts"]), int(option["lot"]), str(option.get("label") or option["key"]))
        try:
            q = self.desk.quotes([contract], spot).get(contract.key)
        except (BrokerError, OSError, ValueError, KeyError) as exc:
            log.warning("option quote failed for %s: %s", contract.key, exc)
            return None
        if q is None:
            return None
        return {"bid": q.bid, "ask": q.ask, "ltp": q.ltp, "spread": q.spread, "at": int(self.clock())}
