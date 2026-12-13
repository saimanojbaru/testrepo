"""Upstox REST: instrument lookup, historical/intraday candles and OAuth token exchange.

Endpoint paths follow the official upstox-python-sdk (v2.32): ``/v3/historical-candle/
{instrumentKey}/{unit}/{interval}/{to_date}/{from_date}`` and the intraday variant. The
historical candle and instrument-master endpoints do not need an access token.
"""

from __future__ import annotations

import gzip
import json
import urllib.parse
from datetime import date, timedelta

from ..bars import bar_from_ohlcv
from ..config import NSE_CLOSE_MIN, NSE_OPEN_MIN
from ..indices import BY_SYMBOL, CONTEXT, canonical_index
from ..models import Bar
from ..net import BrokerError, Http, get_json
from ..timeutil import in_session, parse_timestamp

API = "https://api.upstox.com"
INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
LOGIN_DIALOG = f"{API}/v2/login/authorization/dialog"
TOKEN_URL = f"{API}/v2/login/authorization/token"
MAX_RANGE_DAYS = 28  # the API caps minute candles at about one month per request


def resolve_instruments(http: Http, symbols: list[str], optional: list[str] | None = None) -> dict[str, str]:
    """Map display symbols to Upstox instrument keys.

    ``RELIANCE`` resolves to the NSE equity, ``NIFTY`` / ``SENSEX`` and the other option indices
    to their index keys, and an explicit key such as ``NSE_FO|12345`` is used as given
    (display name = the part after ``|``). An unknown symbol is an error; an unknown ``optional``
    symbol (index members fetched for the drivers) is skipped.
    """
    indices = {name: BY_SYMBOL[name].upstox for s in symbols if (name := canonical_index(s))}
    rest = [s for s in symbols if not canonical_index(s)]
    explicit = {s.split("|", 1)[1]: s for s in rest if "|" in s}
    plain = [s.strip().upper() for s in rest if "|" not in s]
    context = {s: CONTEXT[s].upstox for s in optional or () if s in CONTEXT}
    extra = [s.strip().upper() for s in optional or () if not canonical_index(s) and "|" not in s and s not in CONTEXT]
    if not plain and not extra:
        return {**context, **indices, **explicit}
    rows = json.loads(gzip.decompress(http.get(INSTRUMENTS_URL)))
    table = {r["trading_symbol"]: r["instrument_key"] for r in rows
             if r.get("segment") == "NSE_EQ" and r.get("instrument_type") == "EQ"}
    missing = [s for s in plain if s not in table]
    if missing:
        raise BrokerError(f"unknown NSE symbols for Upstox: {missing} (check spelling; e.g. TATAMOTORS is now TMPV)")
    found = {s: table[s] for s in extra if s in table}
    return {**context, **found, **indices, **{s: table[s] for s in plain}, **explicit}


def _candles_to_bars(symbol: str, candles: list[list]) -> list[Bar]:
    bars = []
    for row in candles:
        ts, o, h, low, c = parse_timestamp(str(row[0])), *map(float, row[1:5])
        if not in_session(ts, NSE_OPEN_MIN, NSE_CLOSE_MIN):
            continue  # Upstox also returns flat post-close rows (15:30-15:40)
        volume = float(row[5]) if len(row) > 5 and row[5] is not None else 0.0
        oi = float(row[6]) if len(row) > 6 and row[6] else None
        bars.append(bar_from_ohlcv(symbol, ts, 1, o, h, low, c, volume, oi))
    return bars


def _auth(token: str | None) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def fetch_history(http: Http, symbol: str, key: str, start: date, end: date, token: str | None = None) -> list[Bar]:
    """1-minute bars for [start, end] (inclusive dates), fetched in month-sized chunks."""
    if end < start:
        raise ValueError("end date is before start date")
    quoted = urllib.parse.quote(key, safe="")
    bars: dict[int, Bar] = {}
    chunk_end = end
    while chunk_end >= start:
        chunk_start = max(start, chunk_end - timedelta(days=MAX_RANGE_DAYS - 1))
        url = f"{API}/v3/historical-candle/{quoted}/minutes/1/{chunk_end.isoformat()}/{chunk_start.isoformat()}"
        payload = get_json(http, url, _auth(token))
        if payload.get("status") != "success":
            raise BrokerError(f"Upstox history for {symbol}: {payload}")
        for bar in _candles_to_bars(symbol, payload["data"]["candles"]):
            bars[bar.start] = bar
        chunk_end = chunk_start - timedelta(days=1)
    return [bars[k] for k in sorted(bars)]


def fetch_intraday(http: Http, symbol: str, key: str, token: str | None = None) -> list[Bar]:
    quoted = urllib.parse.quote(key, safe="")
    payload = get_json(http, f"{API}/v3/historical-candle/intraday/{quoted}/minutes/1", _auth(token))
    if payload.get("status") != "success":
        raise BrokerError(f"Upstox intraday for {symbol}: {payload}")
    return sorted(_candles_to_bars(symbol, payload["data"]["candles"]), key=lambda b: b.start)


def login_url(api_key: str, redirect_uri: str) -> str:
    query = urllib.parse.urlencode({"response_type": "code", "client_id": api_key, "redirect_uri": redirect_uri})
    return f"{LOGIN_DIALOG}?{query}"


def exchange_code(http: Http, api_key: str, api_secret: str, redirect_uri: str, code: str) -> str:
    """Trade the one-time ``code`` from the login redirect for an access token (valid until ~03:30)."""
    raw = http.post(TOKEN_URL, {
        "code": code, "client_id": api_key, "client_secret": api_secret,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code",
    }, {"Accept": "application/json"})
    payload = json.loads(raw)
    token = payload.get("access_token")
    if not token:
        raise BrokerError(f"Upstox did not return an access token: {payload.get('errors') or payload}")
    return str(token)
