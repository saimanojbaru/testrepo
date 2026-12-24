"""Upstox live feed: V3 market-data WebSocket (protobuf) plus REST warm-up history.

Needs only ``websocket-client``; the protobuf messages are decoded by field number with
``protowire``. Field numbers come from Upstox's ``MarketDataFeedV3.proto``:

    FeedResponse {1 type, 2 feeds map<string, Feed>, 3 currentTs int64 (ms)}
    Feed         {1 ltpc LTPC | 2 fullFeed FullFeed | 3 firstLevelWithGreeks}
    FullFeed     {1 marketFF MarketFullFeed | 2 indexFF IndexFullFeed}
    MarketFullFeed {1 ltpc, 2 marketLevel {1 bidAskQuote[] {2 bidP, 4 askP}}, 6 vtt, 7 oi}
    IndexFullFeed  {1 ltpc}
    LTPC         {1 ltp double, 2 ltt int64 (ms), 3 ltq int64, 4 cp double,
                  5 iep DoubleValue {1 value}: the auction's indicative price, sent only while an auction runs}

The access token comes from the daily OAuth login (``obscan login upstox``).
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from typing import Any

from ..models import Bar, Tick
from ..net import Http, UrllibHttp
from ..timeutil import IST
from . import protowire as pw
from .base import FeedEvent
from .cache import HistoryCache
from .socket import SocketRunner, WsFactory, default_ws_factory
from .upstox_rest import fetch_history, fetch_intraday, resolve_instruments

FEED_URL = "wss://api.upstox.com/v3/feed/market-data-feed"
OPCODE_BINARY = 0x2
HISTORY_PAD_DAYS = 4  # calendar padding so weekends/holidays still leave enough sessions


def subscribe_message(keys: list[str], mode: str = "full") -> bytes:
    """Upstox expects the JSON request as a *binary* frame."""
    request = {"guid": uuid.uuid4().hex, "method": "sub", "data": {"mode": mode, "instrumentKeys": keys}}
    return json.dumps(request).encode()


def _best_quote(market: pw.Fields) -> tuple[float | None, float | None]:
    level = pw.message(market, 2)
    quotes = level.get(1, []) if level else []
    if not quotes or not isinstance(quotes[0], bytes):
        return None, None
    quote = pw.parse(quotes[0])
    return pw.double(quote, 2) or None, pw.double(quote, 4) or None


def _feed_parts(feed: pw.Fields) -> tuple[pw.Fields | None, pw.Fields | None]:
    """Return (ltpc, market full feed) from whichever variant this Feed carries."""
    full = pw.message(feed, 2)
    if full is None:
        return pw.message(feed, 1), None
    market = pw.message(full, 1)
    if market is not None:
        return pw.message(market, 1), market
    index = pw.message(full, 2)
    return (pw.message(index, 1) if index else None), None


def feed_to_tick(symbol: str, feed: pw.Fields, fallback_ms: int) -> Tick | None:
    ltpc, market = _feed_parts(feed)
    ltp = pw.double(ltpc, 1) if ltpc else None
    if not ltp:
        return None
    prev_close = pw.double(ltpc, 4) or None  # LTPC.cp: the previous session's close
    wrapped = pw.message(ltpc, 5)  # LTPC.iep: present only during the pre-open and closing auctions
    iep = (pw.double(wrapped, 1) or None) if wrapped is not None else None
    # In an auction the last trade is yesterday's: the indicative price is stamped with the message's own time.
    ts_ms = (fallback_ms if iep is not None else pw.int64(ltpc, 2)) or fallback_ms
    bid = ask = cum = oi = atp = None
    if market is not None:
        bid, ask = _best_quote(market)
        atp = pw.double(market, 5) or None  # MarketFullFeed.atp: average traded price today
        vtt = pw.int64(market, 6)
        cum = float(vtt) if vtt is not None else None
        oi = pw.double(market, 7) or None
    return Tick(symbol=symbol, ts=int(ts_ms // 1000), price=ltp, cum_volume=cum, bid=bid, ask=ask, oi=oi,
                prev_close=prev_close, atp=atp, iep=iep)


def decode_frame(frame: bytes, symbols_by_key: dict[str, str], now_ms: int | None = None) -> list[Tick]:
    """Turn one FeedResponse into ticks for the instruments we track."""
    msg = pw.parse(frame)
    fallback = pw.int64(msg, 3) or (now_ms if now_ms is not None else int(time.time() * 1000))
    ticks = []
    for raw in msg.get(2, []):
        if not isinstance(raw, bytes):
            continue
        entry = pw.parse(raw)
        symbol = symbols_by_key.get(pw.string(entry, 1) or "")
        feed = pw.message(entry, 2)
        if symbol is None or feed is None:
            continue
        tick = feed_to_tick(symbol, feed, fallback)
        if tick is not None:
            ticks.append(tick)
    return ticks


def _display_name(requested: str) -> str:
    return requested.split("|", 1)[1] if "|" in requested else requested.strip().upper()


class UpstoxFeed:
    name = "upstox"
    needs_wall_clock = True

    def __init__(
        self,
        access_token: str,
        symbols: list[str],
        warmup_days: int = 5,
        http: Http | None = None,
        ws_factory: WsFactory = default_ws_factory,
        clock: Callable[[], float] = time.time,
        extras: list[str] | None = None,
        cache: HistoryCache | None = None,
    ) -> None:
        if not access_token:
            raise ValueError("no Upstox access token: log in first (obscan login upstox, or the app's Login)")
        if not symbols:
            raise ValueError("no symbols configured")
        self._token = access_token
        self._requested = symbols
        self.symbols = [_display_name(s) for s in symbols]
        # Index members priced for the drivers only: last price and previous close, no history.
        self.extras = [e for e in extras or () if e not in self.symbols]
        self.warmup_days = warmup_days
        self._http = http or UrllibHttp()
        self._clock = clock
        self._keys: dict[str, str] = {}
        self.history_cache = cache
        self._runner = SocketRunner("upstox", self._connect, self._on_open, self._parse, ws_factory)

    @property
    def last_error(self) -> str | None:
        return self._runner.last_error

    @property
    def connected(self) -> bool:
        return self._runner.connected

    async def _resolve(self) -> dict[str, str]:
        if not self._keys:
            self._keys = await asyncio.to_thread(resolve_instruments, self._http, self._requested, self.extras)
        return self._keys

    def _main_keys(self) -> dict[str, str]:
        extras = set(self.extras)
        return {s: k for s, k in self._keys.items() if s not in extras}

    async def history(self) -> list[Bar]:
        await self._resolve()
        keys = self._main_keys()
        now = self._clock()
        today = datetime.fromtimestamp(now, IST).date()
        start = today - timedelta(days=self.warmup_days + HISTORY_PAD_DAYS)
        yesterday = today - timedelta(days=1)
        bars: list[Bar] = []
        if self.history_cache is not None:
            self.history_cache.prune()
        for symbol, key in keys.items():
            past = self.history_cache.load(symbol, start, yesterday) if self.history_cache is not None else None
            if past is None:
                past = await asyncio.to_thread(fetch_history, self._http, symbol, key, start, yesterday, self._token)
                if self.history_cache is not None:
                    self.history_cache.save(symbol, start, yesterday, past)
            intraday = await asyncio.to_thread(fetch_intraday, self._http, symbol, key, self._token)
            bars.extend(past)
            bars.extend(b for b in intraday if b.start + 60 <= now)  # drop the still-forming minute
        bars.sort(key=lambda b: (b.start, b.symbol))
        return bars

    async def stream(self) -> AsyncIterator[FeedEvent]:
        await self._resolve()
        async for tick in self._runner.ticks():
            yield tick

    async def close(self) -> None:
        await asyncio.to_thread(self._runner.stop)

    # ----- socket callbacks (run on the socket thread) ---------------------------------------
    def _connect(self) -> tuple[str, dict[str, str]]:
        # Same handshake as the official SDK: bearer token on the upgrade request.
        return FEED_URL, {"Authorization": f"Bearer {self._token}"}

    def _on_open(self, ws: Any) -> None:
        main = self._main_keys()
        ws.send(subscribe_message(list(main.values())), opcode=OPCODE_BINARY)
        light = [k for s, k in self._keys.items() if s not in main]
        if light:  # full mode too: the Signals tab's VWAP exits need the traded value and volume, which ltpc lacks
            ws.send(subscribe_message(light, mode="full"), opcode=OPCODE_BINARY)

    def _parse(self, frame: bytes) -> list[Tick]:
        by_key = {key: symbol for symbol, key in self._keys.items()}
        return decode_frame(frame, by_key)
