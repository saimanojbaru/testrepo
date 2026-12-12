"""Zerodha Kite Connect live feed (market data needs a Kite Connect subscription).

Install with ``pip install -e .[kite]``. Credentials come from the environment:
    KITE_API_KEY, KITE_ACCESS_TOKEN   (access tokens expire every day; see ``obscan kite-login``)
Symbols are ``EXCHANGE:TRADINGSYMBOL``, e.g. ``NSE:RELIANCE`` (spot) or ``NFO:RELIANCE26DECFUT``.
Spot is the default recommendation for structure: it has no expiry roll and real volume.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from typing import Any

from ..bars import bar_from_ohlcv
from ..models import Bar, Tick
from ..timeutil import IST, to_epoch
from .base import FeedEvent

log = logging.getLogger(__name__)
QUEUE_LIMIT = 100_000


def _best_price(levels: list[dict[str, Any]] | None) -> float | None:
    if not levels:
        return None
    price = levels[0].get("price")
    return float(price) if price else None  # Kite reports empty depth levels as 0


def normalize_kite_tick(raw: dict[str, Any], symbol: str) -> Tick | None:
    """Convert a KiteTicker FULL-mode tick dict into an engine Tick."""
    price = raw.get("last_price")
    if price is None:
        return None
    stamp = raw.get("exchange_timestamp") or raw.get("last_trade_time")
    # kiteconnect builds naive datetimes with fromtimestamp(); .timestamp() inverts that exactly.
    ts = int(stamp.timestamp()) if isinstance(stamp, datetime) else int(time.time())
    depth = raw.get("depth") or {}
    cum = raw.get("volume_traded")
    oi = raw.get("oi")
    return Tick(
        symbol=symbol,
        ts=ts,
        price=float(price),
        cum_volume=float(cum) if cum is not None else None,
        bid=_best_price(depth.get("buy")),
        ask=_best_price(depth.get("sell")),
        oi=float(oi) if oi else None,
    )


def _default_client(api_key: str, access_token: str) -> Any:  # pragma: no cover - needs network
    from kiteconnect import KiteConnect

    kite = KiteConnect(api_key=api_key)
    kite.set_access_token(access_token)
    return kite


def _default_ticker(api_key: str, access_token: str) -> Any:  # pragma: no cover - needs network
    from kiteconnect import KiteTicker

    return KiteTicker(api_key, access_token)


class KiteFeed:
    name = "kite"
    needs_wall_clock = True

    def __init__(
        self,
        api_key: str,
        access_token: str,
        instruments: list[str],
        warmup_days: int = 5,
        client_factory: Callable[[str, str], Any] = _default_client,
        ticker_factory: Callable[[str, str], Any] = _default_ticker,
    ) -> None:
        if not api_key or not access_token:
            raise ValueError("KITE_API_KEY and KITE_ACCESS_TOKEN must be set (run `obscan kite-login`)")
        bad = [i for i in instruments if ":" not in i]
        if not instruments or bad:
            raise ValueError(f"instruments must look like NSE:RELIANCE; got {bad or instruments}")
        self._api_key = api_key
        self._access_token = access_token
        self._instruments = instruments
        self.symbols = [i.split(":", 1)[1] for i in instruments]
        self.warmup_days = warmup_days
        self._client = client_factory(api_key, access_token)
        self._ticker_factory = ticker_factory
        self._ticker: Any = None
        self._tokens: dict[str, int] = {}

    async def history(self) -> list[Bar]:
        self._tokens = await asyncio.to_thread(self._resolve_tokens)
        to_dt = datetime.now(IST)
        from_dt = to_dt - timedelta(days=self.warmup_days + 4)  # pad for weekends/holidays
        bars: list[Bar] = []
        for symbol, token in self._tokens.items():
            candles = await asyncio.to_thread(self._client.historical_data, token, from_dt, to_dt, "minute")
            for c in candles:
                start = to_epoch(c["date"])
                if start + 60 > time.time():
                    continue  # skip the still-forming minute
                bars.append(bar_from_ohlcv(symbol, start, 1, c["open"], c["high"], c["low"], c["close"],
                                           c.get("volume", 0) or 0, c.get("oi")))
        bars.sort(key=lambda b: (b.start, b.symbol))
        return bars

    async def stream(self) -> AsyncIterator[FeedEvent]:
        if not self._tokens:
            self._tokens = await asyncio.to_thread(self._resolve_tokens)
        by_token = {token: symbol for symbol, token in self._tokens.items()}
        tokens = list(by_token)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Tick] = asyncio.Queue(maxsize=QUEUE_LIMIT)

        def put(tick: Tick) -> None:
            if queue.full():
                log.warning("tick queue full; dropping tick for %s", tick.symbol)
                return
            queue.put_nowait(tick)

        def on_ticks(_ws: Any, ticks: list[dict[str, Any]]) -> None:
            for raw in ticks:
                symbol = by_token.get(raw.get("instrument_token"))
                tick = normalize_kite_tick(raw, symbol) if symbol else None
                if tick is not None:
                    loop.call_soon_threadsafe(put, tick)

        def on_connect(ws: Any, _response: Any) -> None:
            ws.subscribe(tokens)
            ws.set_mode(ws.MODE_FULL, tokens)
            log.info("kite ticker connected; subscribed %d instruments", len(tokens))

        def on_close(_ws: Any, code: Any, reason: Any) -> None:
            log.warning("kite ticker closed: %s %s", code, reason)

        def on_error(_ws: Any, code: Any, reason: Any) -> None:
            log.error("kite ticker error: %s %s", code, reason)

        ticker = self._ticker_factory(self._api_key, self._access_token)
        ticker.on_ticks, ticker.on_connect = on_ticks, on_connect
        ticker.on_close, ticker.on_error = on_close, on_error
        self._ticker = ticker
        ticker.connect(threaded=True)
        while True:
            yield await queue.get()

    async def close(self) -> None:
        if self._ticker is not None:
            await asyncio.to_thread(self._ticker.close)

    def _resolve_tokens(self) -> dict[str, int]:
        exchanges = sorted({i.split(":", 1)[0] for i in self._instruments})
        lookup: dict[str, int] = {}
        for exchange in exchanges:
            for row in self._client.instruments(exchange):
                lookup[f"{exchange}:{row['tradingsymbol']}"] = int(row["instrument_token"])
        missing = [i for i in self._instruments if i not in lookup]
        if missing:
            raise ValueError(f"unknown Kite instruments: {missing}")
        return {i.split(":", 1)[1]: lookup[i] for i in self._instruments}


def login_flow(api_key: str, api_secret: str, read_input: Callable[[str], str] = input) -> str:  # pragma: no cover
    """Interactive daily login: open the URL, paste the request_token, get an access token."""
    from kiteconnect import KiteConnect

    kite = KiteConnect(api_key=api_key)
    print(f"1. Open and log in: {kite.login_url()}")
    request_token = read_input("2. Paste the request_token from the redirect URL: ").strip()
    session = kite.generate_session(request_token, api_secret=api_secret)
    return session["access_token"]
