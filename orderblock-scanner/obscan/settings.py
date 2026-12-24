"""User settings and broker tokens, kept in one JSON file only this user can read.

Desktop: ``~/.obscan/settings.json`` (override the folder with ``OBSCAN_HOME``).
Android: the app's private files directory, which other apps cannot read. There the secrets
(API secrets, access tokens, the Telegram bot token) are also sealed with AES-GCM under a key
held by the Android Keystore (``sealer``), so a copied file or backup does not give them away.
API secrets can also come from the environment (``KITE_API_SECRET``, ``UPSTOX_API_SECRET``)
so they never have to be written to disk on a desktop.
"""

from __future__ import annotations

import json
import os
import urllib.parse
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Protocol

from .indices import INDEX_SYMBOLS, canonical_index
from .timeutil import IST_OFFSET_SEC, SECONDS_PER_DAY

FEEDS = ("sim", "upstox", "kite")
BROKERS = ("upstox", "kite")
# Broker tokens die overnight: Upstox at 03:30 IST, Kite at 06:00 IST.
TOKEN_RESET_MIN = {"upstox": 3 * 60 + 30, "kite": 6 * 60}
DEFAULT_REDIRECT = "https://127.0.0.1/obscan-login"
# A spread of liquid F&O stocks across sectors, so breadth, sector chips and ranks mean something.
DEFAULT_LIVE_SYMBOLS = (
    *INDEX_SYMBOLS,  # NIFTY, SENSEX, BANKNIFTY, BANKEX, FINNIFTY, MIDCPNIFTY: market context
    "RELIANCE", "HDFCBANK", "ICICIBANK", "SBIN", "INFY", "TCS", "AXISBANK", "KOTAKBANK",
    "BHARTIARTL", "ITC", "LT", "BAJFINANCE", "MARUTI", "TMPV", "SUNPHARMA", "HINDUNILVR",
    "WIPRO", "HCLTECH", "TECHM", "BANKBARODA", "PNB", "CANBK", "TATASTEEL", "JSWSTEEL",
    "HINDALCO", "VEDL", "ONGC", "BPCL", "NTPC", "POWERGRID", "TATAPOWER", "CIPLA",
    "DRREDDY", "EICHERMOT", "M&M", "BAJAJ-AUTO", "TVSMOTOR", "HAL", "BEL", "DLF",
    "TITAN", "ASIANPAINT", "NESTLEIND", "ULTRACEMCO", "ADANIPORTS", "ANGELONE", "BSE",
)
# Earlier releases' defaults. A saved list equal to one of them was never customised, so it
# follows the new default (which adds the indices); a hand-edited list is left alone.
_OLD_DEFAULTS = (
    DEFAULT_LIVE_SYMBOLS[len(INDEX_SYMBOLS):len(INDEX_SYMBOLS) + 16],  # 0.1-0.2: 16 stocks
    DEFAULT_LIVE_SYMBOLS[len(INDEX_SYMBOLS):],                         # 0.3: 47 stocks
)
FILE_MODE = 0o600


@dataclass(frozen=True)
class BrokerAuth:
    api_key: str = ""
    api_secret: str = ""
    redirect_uri: str = DEFAULT_REDIRECT
    access_token: str = ""
    token_time: int = 0  # epoch seconds when the access token was issued


@dataclass(frozen=True)
class TelegramSettings:
    bot_token: str = ""
    chat_id: str = ""
    enabled: bool = False


# The Events tab's sources (obscan.news): NSE filings; markets, economy and company news from the outlets; the RBI;
# and news from abroad (the US Fed, BBC Business, OilPrice.com).
NEWS_SOURCES = ("nse", "et", "bs", "cnbc", "mint", "bl", "ndtv", "bt", "gdelt",
                "et_eco", "bs_eco", "mint_eco", "bl_eco", "rbi",
                "et_ind", "bs_co", "mint_co", "bl_co",
                "fed", "bbc", "oil")
NEWS_SOURCES_0_14 = ("nse", "et", "bs", "gdelt")  # every source before 0.15: a saved "all" stays all
NEWS_SOURCES_0_15 = ("nse", "et", "bs", "cnbc", "mint", "bl", "gdelt")  # every source before 0.16


@dataclass(frozen=True)
class NewsSettings:
    enabled: bool = True
    sources: tuple[str, ...] = NEWS_SOURCES

    def __post_init__(self) -> None:
        unknown = [s for s in self.sources if s not in NEWS_SOURCES]
        if unknown:
            raise ValueError(f"news sources must be among {NEWS_SOURCES}, not {unknown}")


MAX_STRATEGY_EXTRA = 100  # stocks priced for the Signals tab only, beyond the F&O list


@dataclass(frozen=True)
class StrategySettings:
    """The Signals tab's three paper strategies (``obscan.strategies``): display and alerts, never an order."""

    enabled: bool = True
    alerts: bool = True           # buzz the phone and Telegram: a new idea loudly, the rest quietly
    fno: bool = True              # also price every F&O stock for them (quotes only, no history, no zone alerts)
    extra: tuple[str, ...] = ()   # more NSE stocks to price for them, such as a smaller order winner

    def __post_init__(self) -> None:
        if len(self.extra) > MAX_STRATEGY_EXTRA:
            raise ValueError(f"at most {MAX_STRATEGY_EXTRA} extra stocks for the Signals tab")


NOTIFY_LEVELS = ("low", "medium", "high", "critical")
INSTRUMENTS = ("options", "futures", "cash")
DIGEST_CHOICES = (0, 15, 30, 60)


@dataclass(frozen=True)
class NotifySettings:
    """Which alerts buzz. Levels are the priority tiers (see ``obscan.priority``)."""

    level: str = "high"            # phone and desktop notifications
    telegram_level: str = "high"
    core: tuple[str, ...] = ()     # symbols one step louder
    muted: tuple[str, ...] = ()    # symbols that never buzz (still listed in the app)
    cooldown_min: int = 5          # per symbol, except critical alerts
    max_per_hour: int = 10         # per channel, except critical alerts
    critical_per_hour: int = 4     # critical alerts have their own, smaller cap
    windows: tuple[str, ...] = ()  # e.g. ("12:00-13:00 critical", "15:15-15:30 off"), IST
    digest_min: int = 0            # push held-back alerts every N minutes (0: only on request)
    risk_per_trade: float = 0.0    # rupees you accept losing per trade; sizes the option lots (0 = off)
    instrument: str = "options"    # what you trade the setups with: sets which costs decide "critical"
    trade_value: float = 500_000.0  # rupees per cash trade, for brokerage in the cost estimate
    max_spread_pct: float = 2.0    # options wider than this (% of premium) are flagged as thin
    profile: str = "tested"        # risk profile: careful, tested or bold (obscan.profiles); gates buzzes only

    def __post_init__(self) -> None:
        if self.level not in NOTIFY_LEVELS or self.telegram_level not in NOTIFY_LEVELS:
            raise ValueError(f"notification levels must be one of {NOTIFY_LEVELS}")
        if not 0 <= self.cooldown_min <= 240 or not 1 <= self.max_per_hour <= 120:
            raise ValueError("cooldown must be 0-240 minutes and the hourly cap 1-120")
        if not 1 <= self.critical_per_hour <= 60:
            raise ValueError("the critical cap must be 1-60 an hour")
        if self.digest_min not in DIGEST_CHOICES:
            raise ValueError(f"digest interval must be one of {DIGEST_CHOICES} minutes")
        if self.risk_per_trade < 0:
            raise ValueError("risk per trade cannot be negative")
        if self.instrument not in INSTRUMENTS:
            raise ValueError(f"instrument must be one of {INSTRUMENTS}")
        if not 10_000 <= self.trade_value <= 100_000_000:
            raise ValueError("trade value must be between ₹10,000 and ₹10 crore")
        if not 0.1 <= self.max_spread_pct <= 50:
            raise ValueError("the spread limit must be 0.1-50% of the premium")
        from .profiles import PROFILE_KEYS

        if self.profile not in PROFILE_KEYS:
            raise ValueError(f"profile must be one of {PROFILE_KEYS}")
        from .priority import parse_windows  # validates; stored as text so the file stays readable

        parse_windows(self.windows)


@dataclass(frozen=True)
class Settings:
    feed: str = "sim"
    symbols: tuple[str, ...] = DEFAULT_LIVE_SYMBOLS
    timeframes: tuple[int, ...] = (5, 15)
    alert_score: int = 60
    warmup_days: int = 5
    index_members: bool = True  # also price the watched indices' other members, for "what's moving"
    upstox: BrokerAuth = field(default_factory=BrokerAuth)
    kite: BrokerAuth = field(default_factory=BrokerAuth)
    telegram: TelegramSettings = field(default_factory=TelegramSettings)
    notify: NotifySettings = field(default_factory=NotifySettings)
    events: tuple[str, ...] = ()  # "2026-12-05 10:00 RBI policy": warnings on the day (see obscan.calendar)
    news: NewsSettings = field(default_factory=NewsSettings)  # the News tab: display only, feeds no alert
    strategies: StrategySettings = field(default_factory=StrategySettings)  # the Signals tab's paper strategies

    def __post_init__(self) -> None:
        if self.feed not in FEEDS:
            raise ValueError(f"feed must be one of {FEEDS}")
        if not self.symbols:
            raise ValueError("at least one symbol is required")
        if not 0 <= self.alert_score <= 100:
            raise ValueError("scores must be between 0 and 100")
        if not self.timeframes or any(tf <= 1 for tf in self.timeframes):
            raise ValueError("timeframes must be minutes above 1, e.g. 5,15")
        from .calendar import parse_events  # validates; kept as text so the file stays readable

        parse_events(self.events)

    def auth(self, broker: str) -> BrokerAuth:
        if broker not in BROKERS:
            raise ValueError(f"broker must be one of {BROKERS}")
        return self.upstox if broker == "upstox" else self.kite

    def with_auth(self, broker: str, **changes: Any) -> Settings:
        return replace(self, **{broker: replace(self.auth(broker), **changes)})


def _known(cls: type, data: Any) -> dict[str, Any]:
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in names} if isinstance(data, dict) else {}


def from_dict(data: dict[str, Any]) -> Settings:
    base = _known(Settings, data)
    for key in ("upstox", "kite"):
        base[key] = BrokerAuth(**_known(BrokerAuth, data.get(key)))
    base["telegram"] = TelegramSettings(**_known(TelegramSettings, data.get("telegram")))
    notify = _known(NotifySettings, data.get("notify"))
    for key in ("core", "muted"):
        if key in notify:
            notify[key] = tuple(s for s in clean_symbols(notify[key]) if s)
    for key, kind in (("cooldown_min", int), ("max_per_hour", int), ("risk_per_trade", float),
                      ("critical_per_hour", int), ("digest_min", int), ("trade_value", float),
                      ("max_spread_pct", float), ("profile", str)):
        if key in notify:
            notify[key] = kind(notify[key])
    if "windows" in notify:
        from .priority import parse_windows, window_text

        notify["windows"] = tuple(window_text(parse_windows(notify["windows"])))
    base["notify"] = NotifySettings(**notify)
    news = _known(NewsSettings, data.get("news"))
    if "enabled" in news:
        news["enabled"] = _flag(news["enabled"])
    if "sources" in news:
        raw = news["sources"].split(",") if isinstance(news["sources"], str) else list(news["sources"] or ())
        news["sources"] = tuple(dict.fromkeys(str(x).strip().lower() for x in raw if str(x).strip()))
        if set(news["sources"]) in (set(NEWS_SOURCES_0_14), set(NEWS_SOURCES_0_15)):  # saved with every source on
            news["sources"] = NEWS_SOURCES
    base["news"] = NewsSettings(**news)
    strat = _known(StrategySettings, data.get("strategies"))
    for key in ("enabled", "alerts", "fno"):
        if key in strat:
            strat[key] = _flag(strat[key])
    if "extra" in strat:
        named = clean_symbols(strat["extra"] or ())
        strat["extra"] = tuple(s for s in named if "|" not in s and not canonical_index(s))  # stocks only
    base["strategies"] = StrategySettings(**strat)
    if "symbols" in base:
        base["symbols"] = clean_symbols(base["symbols"])
        if base["symbols"] in _OLD_DEFAULTS:
            base["symbols"] = DEFAULT_LIVE_SYMBOLS
    if "timeframes" in base:
        base["timeframes"] = tuple(sorted({int(x) for x in base["timeframes"]}))
    if "index_members" in base:
        base["index_members"] = _flag(base["index_members"])
    if "events" in base:
        from .calendar import event_text, parse_events

        base["events"] = tuple(event_text(parse_events(base["events"])))
    return Settings(**base)


def _flag(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def clean_symbols(value: Any) -> tuple[str, ...]:
    items = value.split(",") if isinstance(value, str) else list(value)
    out: list[str] = []
    for item in items:
        text = str(item).strip()
        # One name per index for both brokers; other Upstox keys like "NSE_FO|12345" keep case.
        name = canonical_index(text) or (text if "|" in text else text.upper())
        if name and name not in out:
            out.append(name)
    return tuple(out)


def display_symbol(requested: str) -> str:
    """Name shown in the UI: ``NSE_INDEX|Nifty 50`` -> ``Nifty 50``, ``NFO:X`` -> ``X``."""
    text = requested.strip()
    if "|" in text:
        return text.split("|", 1)[1]
    return text.upper().split(":", 1)[-1]


def token_fresh(auth: BrokerAuth, broker: str, now: float) -> bool:
    """True when the stored access token was issued after the broker's last nightly reset."""
    if not auth.access_token or not auth.token_time:
        return False
    reset_sec = TOKEN_RESET_MIN[broker] * 60
    local = int(now) + IST_OFFSET_SEC
    last_reset = local - (local - reset_sec) % SECONDS_PER_DAY - IST_OFFSET_SEC
    return auth.token_time >= last_reset


def public_view(settings: Settings, now: float) -> dict[str, Any]:
    """Settings safe to show in a UI: secrets become booleans."""
    def broker(name: str) -> dict[str, Any]:
        auth = settings.auth(name)
        return {"api_key": auth.api_key, "redirect_uri": auth.redirect_uri, "has_secret": bool(auth.api_secret),
                "logged_in": token_fresh(auth, name, now), "token_time": auth.token_time}

    tg = settings.telegram
    nt = settings.notify
    return {"feed": settings.feed, "symbols": list(settings.symbols), "timeframes": list(settings.timeframes),
            "alert_score": settings.alert_score, "warmup_days": settings.warmup_days,
            "index_members": settings.index_members, "upstox": broker("upstox"), "kite": broker("kite"),
            "telegram": {"enabled": tg.enabled, "chat_id": tg.chat_id, "has_token": bool(tg.bot_token)},
            "notify": {"level": nt.level, "telegram_level": nt.telegram_level, "core": list(nt.core),
                       "muted": list(nt.muted), "cooldown_min": nt.cooldown_min, "max_per_hour": nt.max_per_hour,
                       "critical_per_hour": nt.critical_per_hour, "windows": list(nt.windows),
                       "digest_min": nt.digest_min, "risk_per_trade": nt.risk_per_trade,
                       "instrument": nt.instrument, "trade_value": nt.trade_value,
                       "max_spread_pct": nt.max_spread_pct, "profile": nt.profile},
            "events": list(settings.events),
            "news": {"enabled": settings.news.enabled, "sources": list(settings.news.sources)},
            "strategies": {"enabled": settings.strategies.enabled, "alerts": settings.strategies.alerts,
                           "fno": settings.strategies.fno, "extra": list(settings.strategies.extra)}}


def apply_update(settings: Settings, update: dict[str, Any]) -> Settings:
    """Merge a UI/CLI update. Empty secret fields mean "keep the stored value"."""
    data = asdict(settings)
    for key in ("feed", "symbols", "timeframes", "alert_score", "warmup_days", "index_members", "events"):
        if key in update:
            data[key] = update[key]
    for section in ("upstox", "kite", "telegram", "notify", "news", "strategies"):
        changes = update.get(section)
        if not isinstance(changes, dict):
            continue
        for key, value in changes.items():
            if key in ("api_secret", "bot_token", "access_token") and not value:
                continue
            if key in data[section] and key != "token_time":
                data[section][key] = value
    return from_dict(data)


def extract_login_code(broker: str, text: str) -> str:
    """Accept either the bare code or the whole redirect URL the browser landed on."""
    raw = text.strip()
    param = "request_token" if broker == "kite" else "code"
    if "?" in raw or raw.startswith("http"):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(raw).query)
        values = query.get(param)
        if not values:
            raise ValueError(f"no {param} in that URL; finish the login and copy the final address")
        return values[0]
    if not raw:
        raise ValueError(f"paste the redirect URL or the {param}")
    return raw


SEALED_PREFIX = "enc:v1:"
SECRET_FIELDS = (("upstox", "api_secret"), ("upstox", "access_token"), ("kite", "api_secret"),
                 ("kite", "access_token"), ("telegram", "bot_token"))


class Sealer(Protocol):
    """Encrypts secrets at rest (the Android app passes one backed by the Keystore)."""

    def seal(self, text: str) -> str: ...

    def open(self, text: str) -> str: ...


class SettingsStore:
    def __init__(self, path: Path | str | None = None, sealer: Sealer | None = None) -> None:
        self.path = Path(path) if path else default_path()
        self.sealer = sealer

    def load(self) -> Settings:
        """The stored settings (without environment overrides, so saving never persists them).

        With a sealer, plain secrets left by an older version are sealed on the spot."""
        if not self.path.is_file():
            return Settings()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"cannot read settings at {self.path}: {exc}") from exc
        plain_found = False
        for group, name in SECRET_FIELDS:
            section = data.get(group)
            value = section.get(name) if isinstance(section, dict) else None
            if not isinstance(value, str) or not value:
                continue
            if value.startswith(SEALED_PREFIX):
                # Without the key (another device, a reinstall) a sealed secret is simply missing.
                section[name] = str(self.sealer.open(value)) if self.sealer is not None else ""
            else:
                plain_found = True
        settings = from_dict(data)
        if plain_found and self.sealer is not None:
            self.save(settings)
        return settings

    def save(self, settings: Settings) -> None:
        data = asdict(settings)
        if self.sealer is not None:
            for group, name in SECRET_FIELDS:
                value = data[group][name]
                if value and not value.startswith(SEALED_PREFIX):
                    data[group][name] = str(self.sealer.seal(value))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, self.path)
        os.chmod(self.path, FILE_MODE)


def with_env(settings: Settings, env: dict[str, str] | None = None) -> Settings:
    """Overlay ``UPSTOX_API_KEY``/``UPSTOX_API_SECRET``/``KITE_...`` from the environment."""
    source = os.environ if env is None else env
    out = settings
    for broker in BROKERS:
        changes = {}
        for name in ("api_key", "api_secret"):
            value = source.get(f"{broker.upper()}_{name.upper()}")
            if value:
                changes[name] = value
        if changes:
            out = out.with_auth(broker, **changes)
    return out


def default_path() -> Path:
    home = os.environ.get("OBSCAN_HOME")
    return (Path(home) if home else Path.home() / ".obscan") / "settings.json"
