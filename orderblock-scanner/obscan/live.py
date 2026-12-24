"""Glue shared by the CLI, the Telegram bot and the Android app: build the feed from saved
settings and run the two-step broker login."""

from __future__ import annotations

import time
from collections.abc import Iterable
from pathlib import Path

from .config import ScannerConfig
from .feeds.base import Feed
from .net import Http, UrllibHttp
from .settings import Settings, extract_login_code, token_fresh, with_env


def scanner_config(settings: Settings) -> ScannerConfig:
    return ScannerConfig(timeframes=settings.timeframes)


def make_feed(settings: Settings, http: Http | None = None, now: float | None = None,
              cache_dir: Path | None = None, also: Iterable[str] = ()) -> Feed:
    """The feed the settings ask for. Raises ValueError with a user-facing reason.

    With ``cache_dir``, finished days of warm-up history are kept there (see ``feeds.cache``). ``also`` names more
    stocks to price on a live feed, as quotes only (no history, no zone engine): the Signals tab's universe. A name the
    broker does not list is skipped."""
    effective = with_env(settings)
    symbols = list(effective.symbols)
    extras = index_extras(symbols) if effective.index_members else []
    if effective.feed == "sim":
        from .feeds.simulator import SimulatedFeed

        return SimulatedFeed(symbols=symbols, extras=extras)
    from .indices import VIX

    extras = [*extras, VIX.symbol]  # India VIX for the Flow tab's volatility line (the practice feed has none)
    extras += [s for s in dict.fromkeys(also) if s not in extras and s not in symbols]
    auth = effective.auth(effective.feed)
    if not token_fresh(auth, effective.feed, time.time() if now is None else now):
        raise ValueError(f"{effective.feed} login has expired (tokens reset every night): log in again")
    from .feeds.cache import HistoryCache

    cache = HistoryCache(cache_dir, effective.feed) if cache_dir is not None else None
    if effective.feed == "upstox":
        from .feeds.upstox import UpstoxFeed

        return UpstoxFeed(auth.access_token, symbols, effective.warmup_days, http=http, extras=extras, cache=cache)
    from .feeds.kite import KiteFeed

    return KiteFeed(auth.api_key, auth.access_token, symbols, effective.warmup_days, http=http, extras=extras,
                    cache=cache)


def index_extras(symbols: list[str]) -> list[str]:
    """Members of the watched indices that are not watched themselves, for the index drivers."""
    from .drivers import basket
    from .indices import canonical_index

    watched = set(symbols)
    out: list[str] = []
    for s in symbols:
        b = basket(canonical_index(s) or "")
        for m in b.members if b else ():
            if m.symbol not in watched and m.symbol not in out:
                out.append(m.symbol)
    return out


def login_url(settings: Settings, broker: str) -> str:
    auth = with_env(settings).auth(broker)
    if not auth.api_key:
        raise ValueError(f"set the {broker} API key first")
    if broker == "upstox":
        from .feeds.upstox_rest import login_url as upstox_url

        return upstox_url(auth.api_key, auth.redirect_uri)
    from .feeds.kite import login_url as kite_url

    return kite_url(auth.api_key)


def complete_login(settings: Settings, broker: str, redirect: str, http: Http | None = None,
                   now: float | None = None) -> Settings:
    """Exchange the code from the login redirect and return settings holding the new token."""
    auth = with_env(settings).auth(broker)
    if not auth.api_key or not auth.api_secret:
        raise ValueError(f"set the {broker} API key and secret first")
    code = extract_login_code(broker, redirect)
    client = http or UrllibHttp()
    if broker == "upstox":
        from .feeds.upstox_rest import exchange_code

        token = exchange_code(client, auth.api_key, auth.api_secret, auth.redirect_uri, code)
    else:
        from .feeds.kite import exchange_request_token

        token = exchange_request_token(client, auth.api_key, auth.api_secret, code)
    issued = int(time.time() if now is None else now)
    return settings.with_auth(broker, access_token=token, token_time=issued)
