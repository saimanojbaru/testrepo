"""Zerodha Kite Connect live feed: binary WebSocket ticks plus REST warm-up history.

Market data needs a paid Kite Connect app (api_key + api_secret from developers.kite.trade).
The access token comes from the daily login (``obscan login kite``) and expires around 06:00.
Symbols are plain NSE names (``RELIANCE``), index names (``NIFTY``, ``SENSEX``; see indices.py)
or ``EXCHANGE:TRADINGSYMBOL`` (``NFO:NIFTY26DECFUT``).

The binary layout mirrors the official kiteconnect client (``KiteTicker._parse_binary``):
big-endian, a 2-byte packet count, then per packet a 2-byte length and the packet.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import struct
import time
import urllib.parse
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from typing import Any

from ..bars import bar_from_ohlcv
from ..config import NSE_CLOSE_MIN, NSE_OPEN_MIN
from ..indices import BY_SYMBOL, CONTEXT, canonical_index
from ..models import Bar, Tick
from ..net import BrokerError, Http, UrllibHttp, get_json
from ..timeutil import IST, in_session, parse_timestamp
from .base import FeedEvent
from .cache import HistoryCache
from .socket import SocketRunner, WsFactory, default_ws_factory

API = "https://api.kite.trade"
LOGIN_URL = "https://kite.zerodha.com/connect/login"
SOCKET_URL = "wss://ws.kite.trade"
HISTORY_CHUNK_DAYS = 60  # Kite caps minute candles at 60 days per request
HISTORY_PAD_DAYS = 4

DIVISORS = {3: 10_000_000.0, 6: 10_000.0, 12: 10_000.0}  # cds, bcd, nco; everything else is paise
DEPTH_OFFSET, DEPTH_ENTRY, DEPTH_SIDE = 64, 12, 5


# ----- binary ticks --------------------------------------------------------------------------
def _u32(buf: bytes, start: int) -> int:
    return struct.unpack_from(">I", buf, start)[0]


def _price(buf: bytes, start: int, divisor: float) -> float:
    return _u32(buf, start) / divisor


def parse_packet(packet: bytes) -> dict[str, Any] | None:
    """Decode one packet into a flat dict (fields absent in shorter modes are omitted)."""
    if len(packet) < 8:
        return None
    token = _u32(packet, 0)
    divisor = DIVISORS.get(token & 0xFF, 100.0)
    out: dict[str, Any] = {"token": token, "ltp": _price(packet, 4, divisor)}
    size = len(packet)
    if size in (28, 32):  # index packets (quote/full)
        out["open"] = _price(packet, 16, divisor)
        out["close"] = _price(packet, 20, divisor)  # the previous session's close
        if size == 32:
            out["ts"] = _u32(packet, 28)
        return out
    if size in (44, 184):
        out["atp"] = _price(packet, 12, divisor)  # average traded price today
        out["volume"] = _u32(packet, 16)
        out["open"] = _price(packet, 28, divisor)  # the day's open: the pre-open auction's price, once it is out
        out["close"] = _price(packet, 40, divisor)
        if size == 184:
            out["last_trade_time"] = _u32(packet, 44)
            out["oi"] = _u32(packet, 48)
            out["ts"] = _u32(packet, 60)
            buy = DEPTH_OFFSET
            sell = DEPTH_OFFSET + DEPTH_SIDE * DEPTH_ENTRY
            out["bid"] = _price(packet, buy + 4, divisor)
            out["ask"] = _price(packet, sell + 4, divisor)
    return out


def split_frame(frame: bytes) -> list[bytes]:
    if len(frame) < 2:
        return []  # 1-byte heartbeat
    count = struct.unpack_from(">H", frame, 0)[0]
    packets, pos = [], 2
    for _ in range(count):
        if pos + 2 > len(frame):
            raise ValueError("truncated Kite frame")
        length = struct.unpack_from(">H", frame, pos)[0]
        packet = frame[pos + 2:pos + 2 + length]
        if len(packet) != length:
            raise ValueError("truncated Kite packet")
        packets.append(packet)
        pos += 2 + length
    return packets


def packet_to_tick(raw: dict[str, Any], symbol: str, now: float) -> Tick:
    ts = raw.get("ts") or raw.get("last_trade_time") or int(now)
    volume = raw.get("volume")
    return Tick(
        symbol=symbol,
        ts=int(ts),
        price=raw["ltp"],
        cum_volume=float(volume) if volume is not None else None,
        bid=raw.get("bid") or None,  # Kite reports an empty depth level as 0
        ask=raw.get("ask") or None,
        oi=float(raw["oi"]) if raw.get("oi") else None,
        prev_close=raw.get("close") or None,
        atp=raw.get("atp") or None,
        open=raw.get("open") or None,
    )


def decode_frame(frame: bytes, symbols_by_token: dict[int, str], now: float | None = None) -> list[Tick]:
    clock = time.time() if now is None else now
    ticks = []
    for packet in split_frame(frame):
        raw = parse_packet(packet)
        symbol = symbols_by_token.get(raw["token"]) if raw else None
        if raw and symbol and raw["ltp"] > 0:
            ticks.append(packet_to_tick(raw, symbol, clock))
    return ticks


# ----- REST ----------------------------------------------------------------------------------
def login_url(api_key: str) -> str:
    return f"{LOGIN_URL}?{urllib.parse.urlencode({'api_key': api_key, 'v': 3})}"


def exchange_request_token(http: Http, api_key: str, api_secret: str, request_token: str) -> str:
    """Trade the ``request_token`` from the login redirect for the day's access token."""
    checksum = hashlib.sha256(f"{api_key}{request_token}{api_secret}".encode()).hexdigest()
    raw = http.post(f"{API}/session/token", {"api_key": api_key, "request_token": request_token,
                                             "checksum": checksum}, {"X-Kite-Version": "3"})
    payload = json.loads(raw)
    token = (payload.get("data") or {}).get("access_token")
    if not token:
        raise BrokerError(f"Kite did not return an access token: {payload.get('message') or payload}")
    return str(token)


def _headers(api_key: str, access_token: str) -> dict[str, str]:
    return {"X-Kite-Version": "3", "Authorization": f"token {api_key}:{access_token}"}


def instrument_name(requested: str) -> tuple[str, str]:
    """``RELIANCE`` -> (``NSE:RELIANCE``, ``RELIANCE``); ``NFO:X`` -> (``NFO:X``, ``X``);
    ``SENSEX`` -> (``BSE:SENSEX``, ``SENSEX``) and likewise for the other option indices."""
    index = canonical_index(requested)
    if index:
        return BY_SYMBOL[index].kite, index
    text = requested.strip().upper()
    if text in CONTEXT:
        return CONTEXT[text].kite, text
    full = text if ":" in text else f"NSE:{text}"
    return full, full.split(":", 1)[1]


def resolve_tokens(http: Http, api_key: str, access_token: str, symbols: list[str],
                   optional: list[str] | None = None) -> dict[str, int]:
    """Instrument tokens by display name. Unknown ``optional`` symbols (index members for the
    drivers) are skipped; any other unknown symbol is an error."""
    wanted = dict(instrument_name(s) for s in symbols)
    extra = {full: name for full, name in map(instrument_name, optional or ()) if full not in wanted}
    lookup: dict[str, int] = {}
    for exchange in sorted({full.split(":", 1)[0] for full in [*wanted, *extra]}):
        text = http.get(f"{API}/instruments/{exchange}", _headers(api_key, access_token)).decode()
        for row in csv.DictReader(io.StringIO(text)):
            lookup[f"{exchange}:{row['tradingsymbol']}"] = int(row["instrument_token"])
    missing = [full for full in wanted if full not in lookup]
    if missing:
        raise BrokerError(f"unknown Kite instruments: {missing} (e.g. TATAMOTORS is now TMPV)")
    found = {name: lookup[full] for full, name in extra.items() if full in lookup}
    return {**found, **{name: lookup[full] for full, name in wanted.items()}}


def _fmt(dt: datetime) -> str:
    return dt.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")


def fetch_history(http: Http, api_key: str, access_token: str, symbol: str, token: int,
                  start: datetime, end: datetime) -> list[Bar]:
    bars: dict[int, Bar] = {}
    chunk_start = start
    while chunk_start < end:
        chunk_end = min(end, chunk_start + timedelta(days=HISTORY_CHUNK_DAYS))
        query = urllib.parse.urlencode({"from": _fmt(chunk_start), "to": _fmt(chunk_end), "continuous": 0, "oi": 0})
        payload = get_json(http, f"{API}/instruments/historical/{token}/minute?{query}",
                           _headers(api_key, access_token))
        if payload.get("status") != "success":
            raise BrokerError(f"Kite history for {symbol}: {payload.get('message') or payload}")
        for row in payload["data"]["candles"]:
            ts = parse_timestamp(str(row[0]))
            if in_session(ts, NSE_OPEN_MIN, NSE_CLOSE_MIN):
                bars[ts] = bar_from_ohlcv(symbol, ts, 1, *map(float, row[1:5]), float(row[5] or 0), None)
        chunk_start = chunk_end
    return [bars[k] for k in sorted(bars)]


# ----- feed ----------------------------------------------------------------------------------
class KiteFeed:
    name = "kite"
    needs_wall_clock = True

    def __init__(
        self,
        api_key: str,
        access_token: str,
        symbols: list[str],
        warmup_days: int = 5,
        http: Http | None = None,
        ws_factory: WsFactory = default_ws_factory,
        clock: Callable[[], float] = time.time,
        extras: list[str] | None = None,
        cache: HistoryCache | None = None,
    ) -> None:
        if not api_key or not access_token:
            raise ValueError("no Kite access token: log in first (obscan login kite, or the app's Login)")
        if not symbols:
            raise ValueError("no symbols configured")
        self._api_key = api_key
        self._access_token = access_token
        self._requested = symbols
        self.symbols = [instrument_name(s)[1] for s in symbols]
        # Index members priced for the drivers only: quote mode (it carries the previous close), no history.
        self.extras = [e for e in extras or () if e not in self.symbols]
        self.warmup_days = warmup_days
        self._http = http or UrllibHttp()
        self._clock = clock
        self._tokens: dict[str, int] = {}
        self.history_cache = cache
        self._runner = SocketRunner("kite", self._connect, self._on_open, self._parse, ws_factory)

    @property
    def last_error(self) -> str | None:
        return self._runner.last_error

    @property
    def connected(self) -> bool:
        return self._runner.connected

    async def _resolve(self) -> dict[str, int]:
        if not self._tokens:
            self._tokens = await asyncio.to_thread(resolve_tokens, self._http, self._api_key,
                                                   self._access_token, self._requested, self.extras)
        return self._tokens

    def _main_tokens(self) -> dict[str, int]:
        extras = set(self.extras)
        return {s: t for s, t in self._tokens.items() if s not in extras}

    async def history(self) -> list[Bar]:
        await self._resolve()
        tokens = self._main_tokens()
        now = self._clock()
        end = datetime.fromtimestamp(now, IST)
        start = end - timedelta(days=self.warmup_days + HISTORY_PAD_DAYS)
        midnight = end.replace(hour=0, minute=0, second=0, microsecond=0)
        first, yesterday = start.date(), (midnight - timedelta(days=1)).date()
        bars: list[Bar] = []
        if self.history_cache is not None:
            self.history_cache.prune()
        for symbol, token in tokens.items():
            past = self.history_cache.load(symbol, first, yesterday) if self.history_cache is not None else None
            if past is None:  # one request for the whole window; the finished days go to the cache
                got = await asyncio.to_thread(fetch_history, self._http, self._api_key, self._access_token,
                                              symbol, token, start, end)
                past = [b for b in got if b.start < midnight.timestamp()]
                todays = [b for b in got if b.start >= midnight.timestamp()]
                if self.history_cache is not None:
                    self.history_cache.save(symbol, first, yesterday, past)
            else:  # the finished days came from disk: ask only for today's
                todays = await asyncio.to_thread(fetch_history, self._http, self._api_key, self._access_token,
                                                 symbol, token, midnight, end)
            bars.extend(past)
            bars.extend(b for b in todays if b.start + 60 <= now)  # drop the still-forming minute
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
        query = urllib.parse.urlencode({"api_key": self._api_key, "access_token": self._access_token})
        return f"{SOCKET_URL}?{query}", {"X-Kite-Version": "3"}

    def _on_open(self, ws: Any) -> None:
        main = list(self._main_tokens().values())
        light = [t for t in self._tokens.values() if t not in set(main)]
        ws.send(json.dumps({"a": "subscribe", "v": main + light}))
        ws.send(json.dumps({"a": "mode", "v": ["full", main]}))
        if light:
            ws.send(json.dumps({"a": "mode", "v": ["quote", light]}))

    def _parse(self, frame: bytes) -> list[Tick]:
        by_token = {token: symbol for symbol, token in self._tokens.items()}
        return decode_frame(frame, by_token, self._clock())
