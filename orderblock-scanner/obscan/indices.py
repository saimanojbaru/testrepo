"""The six option indices, under one name each for both brokers.

Type ``NIFTY`` or ``SENSEX`` in the symbol list and each feed subscribes to its own key.
Keys were checked against the brokers' instrument masters (Upstox NSE/BSE JSON, Kite
NSE/BSE CSV, Dec 2026).

Indices are shown as market context, not as trade setups: on 13 months of real 1-minute
data the same zone rules that beat random entries on stocks lost to them on every one of
these indices (README, "Indices").
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class IndexSpec:
    symbol: str   # the name used everywhere in obscan
    name: str     # full name for the UI
    upstox: str   # Upstox instrument key
    kite: str     # Kite EXCHANGE:TRADINGSYMBOL
    level: float  # illustrative starting level for the practice feed only


INDICES: tuple[IndexSpec, ...] = (
    IndexSpec("NIFTY", "Nifty 50", "NSE_INDEX|Nifty 50", "NSE:NIFTY 50", 26000.0),
    IndexSpec("SENSEX", "BSE Sensex", "BSE_INDEX|SENSEX", "BSE:SENSEX", 85000.0),
    IndexSpec("BANKNIFTY", "Nifty Bank", "NSE_INDEX|Nifty Bank", "NSE:NIFTY BANK", 59000.0),
    IndexSpec("BANKEX", "BSE Bankex", "BSE_INDEX|BANKEX", "BSE:BANKEX", 66000.0),
    IndexSpec("FINNIFTY", "Nifty Financial Services", "NSE_INDEX|Nifty Fin Service", "NSE:NIFTY FIN SERVICE",
              27500.0),
    IndexSpec("MIDCPNIFTY", "Nifty Midcap Select", "NSE_INDEX|NIFTY MID SELECT", "NSE:NIFTY MID SELECT", 13500.0),
)
BY_SYMBOL: dict[str, IndexSpec] = {s.symbol: s for s in INDICES}
INDEX_SYMBOLS: tuple[str, ...] = tuple(s.symbol for s in INDICES)

# Context instruments: priced alongside the extras (no engine, no tile, no history). India VIX is
# NIFTY's 30-day implied volatility, for the Flow tab's volatility line.
VIX = IndexSpec("INDIAVIX", "India VIX", "NSE_INDEX|India VIX", "NSE:INDIA VIX", 14.0)
CONTEXT: dict[str, IndexSpec] = {VIX.symbol: VIX}


def _squash(text: str) -> str:
    return text.replace(" ", "").replace("_", "").upper()


# Every spelling people use, including both brokers' own keys, maps to the one name.
_ALIASES: dict[str, str] = {}
for _spec in INDICES:
    for _form in (_spec.symbol, _spec.name, _spec.upstox, _spec.kite, _spec.kite.split(":", 1)[1],
                  _spec.upstox.split("|", 1)[1]):
        _ALIASES[_squash(_form)] = _spec.symbol
_ALIASES.update({_squash(k): v for k, v in {
    "NIFTY50": "NIFTY", "BSESENSEX": "SENSEX", "BSEBANKEX": "BANKEX", "MIDCAPNIFTY": "MIDCPNIFTY",
    "NIFTYMIDCAPSELECT": "MIDCPNIFTY", "NIFTYFINSERVICE": "FINNIFTY", "NIFTYFINANCIALSERVICES": "FINNIFTY",
}.items()})


def canonical_index(text: str) -> str | None:
    """``nifty 50`` / ``NSE_INDEX|Nifty 50`` / ``NSE:NIFTY 50`` -> ``NIFTY``; anything else -> None.

    Futures and options (``NFO:NIFTY26DECFUT``) are not indices and stay as typed.
    """
    return _ALIASES.get(_squash(text.strip()))
