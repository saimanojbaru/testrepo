"""Expired option history (read-only): what to fetch from Upstox's expired-instruments API and how it is saved.

The calls, all GETs made with the app's own Upstox login (Upstox serves this API on its Plus plan):

1. ``/v2/expired-instruments/expiries?instrument_key=NSE_INDEX|Nifty 50`` (and ``NSE_INDEX|Nifty Bank``);
2. ``/v2/expired-instruments/option/contract?instrument_key=...&expiry_date=YYYY-MM-DD`` (futures:
   ``/future/contract``): each contract's expired instrument key, strike, type and lot size;
3. ``/v2/expired-instruments/historical-candle/{expired_instrument_key}/1minute/{to}/{from}``: one request per
   contract per calendar month of its window, each candle ``[timestamp, open, high, low, close, volume, oi]``.

A contract's window runs from three months before its expiry (Set A: not before 1 Jul 2026) to the expiry. Each
expiry is saved as zips of at most 24 MB named ``{UND}_{EXPIRY}_pNN.zip``, one CSV in each, and a contract's rows are
never split across two zips. No other endpoint is ever called: the job runner is :mod:`obscan.expireddesk`.
"""

from __future__ import annotations

import csv
import io
import os
import urllib.parse
import zipfile
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .timeutil import IST, parse_timestamp

API = "https://api.upstox.com/v2/expired-instruments"
FOLDER = "upstox_expired"  # the phone's Download/upstox_expired
INTERVAL = "1minute"
UNDERLYINGS = {"NIFTY": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank"}
NAMES = {"NIFTY": "NIFTY", "BANKNIFTY": "Bank Nifty"}
COLUMNS = ("date", "timestamp", "underlying", "expiry", "strike", "option_type", "open", "high", "low", "close",
           "volume", "oi", "instrument_key", "lot_size")
HEADER = ",".join(COLUMNS) + "\r\n"
WINDOW_MONTHS = 3
MAX_ZIP_BYTES = 24_000_000  # 24 MB, which is also under 24 MiB
ZIP_MARGIN = 512 * 1024     # room for the compressor's buffered bytes and the zip's own records
LEVEL = 6                   # deflate level, for the zips and for the size each contract is expected to add


@dataclass(frozen=True)
class FetchSet:
    """One choice on the screen: which expiries of which underlyings, and the earliest candle wanted."""

    id: str
    label: str
    kind: str                # "option" or "future"
    unds: tuple[str, ...]
    first: date | None       # the earliest expiry kept (None: as far back as Upstox serves)
    last: date               # the latest expiry kept
    floor: date | None       # no candle before this day
    cadence: str = "all"     # "all" expiries, only the "monthly" ones (the last of each month) or only "weekly"


SETS: dict[str, FetchSet] = {
    "A": FetchSet("A", "NIFTY and Bank Nifty options expiring 1 Jul to 30 Sep 2026, from 1 Jul 2026", "option",
                  ("NIFTY", "BANKNIFTY"), date(2026, 7, 1), date(2026, 9, 30), date(2026, 7, 1)),
    "futures": FetchSet("futures", "NIFTY and Bank Nifty index futures that expired before Jun 2026, as far back "
                        "as Upstox serves", "future", ("NIFTY", "BANKNIFTY"), None, date(2026, 5, 31), None,
                        cadence="monthly"),
    "bnweekly": FetchSet("bnweekly", "Bank Nifty weekly options that expired before Mar 2024, as far back as "
                         "Upstox serves", "option", ("BANKNIFTY",), None, date(2024, 2, 29), None, cadence="weekly"),
}
SET_ORDER = ("A", "futures", "bnweekly")


@dataclass(frozen=True)
class Target:
    """One expiry of one underlying: its contracts are fetched over [start, expiry] and saved together."""

    set_id: str
    und: str
    kind: str
    expiry: date
    start: date

    @property
    def tag(self) -> str:
        return self.und + ("FUT" if self.kind == "future" else "")

    @property
    def name(self) -> str:
        return f"{self.tag}_{self.expiry.isoformat()}"

    def label(self) -> str:
        what = "futures" if self.kind == "future" else "options"
        return f"{NAMES[self.und]} {what} expiring {self.expiry.strftime('%d %b %Y')}"

    def chunks(self) -> list[tuple[date, date]]:
        return month_chunks(self.start, self.expiry)

    def as_dict(self) -> dict[str, str]:
        return {"set": self.set_id, "und": self.und, "kind": self.kind, "expiry": self.expiry.isoformat(),
                "start": self.start.isoformat()}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Target:
        return cls(str(d["set"]), str(d["und"]), str(d["kind"]), date.fromisoformat(d["expiry"]),
                   date.fromisoformat(d["start"]))


@dataclass(frozen=True)
class Contract:
    key: str                 # the expired instrument key, e.g. NSE_FO|47983|17-04-2025
    strike: float | None     # None for a future
    option_type: str         # CE or PE; "" for a future
    lot_size: int
    symbol: str

    def as_dict(self) -> dict[str, Any]:
        return {"key": self.key, "strike": self.strike, "type": self.option_type, "lot": self.lot_size,
                "symbol": self.symbol}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Contract:
        strike = d.get("strike")
        return cls(str(d["key"]), float(strike) if strike is not None else None, str(d.get("type", "")),
                   int(d.get("lot") or 0), str(d.get("symbol", "")))


# ----- windows ---------------------------------------------------------------------------------
def month_end(day: date) -> date:
    return date(day.year + day.month // 12, day.month % 12 + 1, 1) - timedelta(days=1)


def months_back(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 - months
    first = date(index // 12, index % 12 + 1, 1)
    return first.replace(day=min(day.day, month_end(first).day))


def window(expiry: date, floor: date | None) -> tuple[date, date]:
    """[max(floor, expiry - 3 months), expiry]."""
    start = months_back(expiry, WINDOW_MONTHS)
    return (max(start, floor) if floor is not None else start), expiry


def month_chunks(start: date, end: date) -> list[tuple[date, date]]:
    """The window cut at calendar months: one candle request each."""
    chunks: list[tuple[date, date]] = []
    cur = start
    while cur <= end:
        last = month_end(cur)
        chunks.append((cur, min(last, end)))
        cur = last + timedelta(days=1)
    return chunks


def monthly_expiries(expiries: Iterable[date]) -> set[date]:
    """The last expiry of each calendar month in the list: the monthly contracts; the rest are weeklies."""
    last: dict[tuple[int, int], date] = {}
    for day in expiries:
        key = (day.year, day.month)
        if key not in last or day > last[key]:
            last[key] = day
    return set(last.values())


def targets_for(fs: FetchSet, und: str, expiries: Iterable[date]) -> list[Target]:
    """The set's expiries of ``und`` among those Upstox lists. Futures expire with the month's last options
    expiry, so only those dates are asked for; a weekly is any other."""
    listed = sorted(set(expiries))
    monthly = monthly_expiries(listed)
    cadence = {"all": lambda e: True, "monthly": lambda e: e in monthly, "weekly": lambda e: e not in monthly}
    kept = [e for e in listed if (fs.first is None or e >= fs.first) and e <= fs.last and cadence[fs.cadence](e)]
    return [Target(fs.id, und, fs.kind, e, window(e, fs.floor)[0]) for e in kept]


# ----- the three calls ---------------------------------------------------------------------------
def _q(text: str) -> str:
    return urllib.parse.quote(text, safe="")


def expiries_url(und: str) -> str:
    return f"{API}/expiries?instrument_key={_q(UNDERLYINGS[und])}"


def contracts_url(kind: str, und: str, expiry: date) -> str:
    if kind not in ("option", "future"):
        raise ValueError(f"kind must be option or future, not {kind!r}")
    return f"{API}/{kind}/contract?instrument_key={_q(UNDERLYINGS[und])}&expiry_date={expiry.isoformat()}"


def candles_url(key: str, start: date, end: date) -> str:
    return f"{API}/historical-candle/{_q(key)}/{INTERVAL}/{end.isoformat()}/{start.isoformat()}"


def _data(payload: Any, what: str) -> Any:
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValueError(f"{what}: Upstox's answer has no data")
    return payload["data"]


def parse_expiries(payload: Any) -> list[date]:
    days = set()
    for item in _data(payload, "expiries") or []:
        try:
            days.add(date.fromisoformat(str(item)[:10]))
        except ValueError:
            continue
    return sorted(days)


def parse_contracts(payload: Any, kind: str) -> list[Contract]:
    wanted = ("CE", "PE") if kind == "option" else ("FUT",)
    found: dict[str, Contract] = {}
    for row in _data(payload, "contracts") or []:
        if not isinstance(row, dict) or not row.get("instrument_key"):
            continue
        itype = str(row.get("instrument_type", "")).upper()
        if itype not in wanted:
            continue
        strike = row.get("strike_price") if kind == "option" else None
        found[str(row["instrument_key"])] = Contract(
            str(row["instrument_key"]), float(strike) if strike is not None else None,
            itype if kind == "option" else "", int(row.get("lot_size") or row.get("minimum_lot") or 0),
            str(row.get("trading_symbol", "")))
    return sorted(found.values(), key=lambda c: (c.strike or 0.0, c.option_type, c.key))


def parse_candles(payload: Any) -> list[list[Any]]:
    data = _data(payload, "candles")
    rows = data.get("candles") if isinstance(data, dict) else None
    return [r for r in rows or [] if isinstance(r, list) and len(r) >= 5]


# ----- rows --------------------------------------------------------------------------------------
def num(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else repr(value)
    return str(value)


def contract_rows(target: Target, contract: Contract, candles: Iterable[list[Any]]) -> tuple[bytes, int]:
    """The contract's CSV lines (no header), oldest first, one per candle; and how many there are."""
    stamped: dict[int, list[Any]] = {}
    for row in candles:
        try:
            stamped[parse_timestamp(str(row[0]))] = row
        except (ValueError, TypeError):
            continue
    buf = io.StringIO()
    out = csv.writer(buf)
    expiry = target.expiry.isoformat()
    for ts in sorted(stamped):
        row = stamped[ts]
        when = datetime.fromtimestamp(ts, IST).isoformat()
        out.writerow([when[:10], when, target.und, expiry, num(contract.strike), contract.option_type,
                      *(num(v) for v in row[1:5]), num(row[5] if len(row) > 5 else None),
                      num(row[6] if len(row) > 6 else None), contract.key, contract.lot_size or ""])
    return buf.getvalue().encode(), len(stamped)


def _publish(tmp: Path, path: Path) -> Path:
    os.replace(tmp, path)
    return path


def pack(name: str, bodies: Iterable[bytes], out_dir: Path, cap: int = MAX_ZIP_BYTES,
         suffix: str = "p") -> list[Path]:
    """Writes ``{name}_pNN.zip`` (``suffix`` "p"; "test" makes ``{name}_test.zip``), each holding one CSV of the
    same name with the header and whole contracts, starting a new zip before one would pass ``cap`` bytes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    header = HEADER.encode()
    header_size = len(zlib.compress(header, LEVEL))
    paths: list[Path] = []
    zf: zipfile.ZipFile | None = None
    entry: Any = None
    tmp = path = Path()
    used = 0

    def part_name() -> str:
        return f"{name}_test" if suffix == "test" else f"{name}_p{len(paths) + 1:02d}"

    for body in bodies:
        if not body:
            continue
        size = len(zlib.compress(body, LEVEL))
        if entry is not None and zf is not None and used > header_size and used + size + ZIP_MARGIN > cap:
            entry.close()
            zf.close()
            paths.append(_publish(tmp, path))
            entry = zf = None
        if entry is None:
            stem = part_name()
            path = out_dir / f"{stem}.zip"
            tmp = out_dir / f"{stem}.zip.tmp"
            zf = zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=LEVEL)
            entry = zf.open(f"{stem}.csv", "w")
            entry.write(header)
            used = header_size
        entry.write(body)
        used += size
    if entry is not None and zf is not None:
        entry.close()
        zf.close()
        paths.append(_publish(tmp, path))
    return paths
