"""Replay 1-minute OHLCV bars from CSV files, e.g. exported from your broker's historical API.

Expected columns (header names are case-insensitive; extra columns are ignored):
    timestamp | date | datetime, open, high, low, close, volume[, oi]
Timestamps may be epoch seconds/ms or ISO-8601; naive timestamps are read as IST.
"""

from __future__ import annotations

import asyncio
import csv
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

from ..bars import bar_from_ohlcv
from ..models import Bar, Heartbeat
from ..timeutil import IST, ist_day, parse_timestamp
from .base import FeedEvent

TIME_COLUMNS = ("timestamp", "datetime", "date", "time")


def load_csv(path: str | Path, symbol: str) -> list[Bar]:
    path = Path(path)
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise ValueError(f"{path}: empty file")
        cols = {name.strip().lower(): name for name in reader.fieldnames}
        time_col = next((cols[c] for c in TIME_COLUMNS if c in cols), None)
        missing = [c for c in ("open", "high", "low", "close") if c not in cols]
        if time_col is None or missing:
            raise ValueError(f"{path}: need a timestamp column and open/high/low/close; missing {missing}")
        bars = []
        for line_no, row in enumerate(reader, start=2):
            try:
                bars.append(_row_to_bar(row, cols, time_col, symbol))
            except (ValueError, TypeError) as exc:
                raise ValueError(f"{path}:{line_no}: {exc}") from exc
    bars.sort(key=lambda b: b.start)
    return _dedupe(bars)


def save_csv(bars: list[Bar], path: str | Path) -> None:
    """Write 1-minute bars in the format ``load_csv`` reads (timestamps in IST)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["timestamp", "open", "high", "low", "close", "volume", "oi"])
        for b in bars:
            stamp = datetime.fromtimestamp(b.start, IST).isoformat()
            writer.writerow([stamp, b.open, b.high, b.low, b.close, int(b.volume), "" if b.oi is None else int(b.oi)])


def load_dir(directory: str | Path) -> dict[str, Path]:
    """``SYMBOL.csv`` files in a folder, keyed by symbol."""
    files = {p.stem.upper(): p for p in sorted(Path(directory).glob("*.csv"))}
    if not files:
        raise ValueError(f"no .csv files in {directory}")
    return files


def _row_to_bar(row: dict[str, str], cols: dict[str, str], time_col: str, symbol: str) -> Bar:
    start = parse_timestamp(row[time_col])
    start -= start % 60
    o, h, low, c = (float(row[cols[k]]) for k in ("open", "high", "low", "close"))
    if not (low <= min(o, c) and max(o, c) <= h):
        raise ValueError(f"inconsistent OHLC {o}/{h}/{low}/{c}")
    volume = float(row[cols["volume"]]) if "volume" in cols and row[cols["volume"]] else 0.0
    oi = float(row[cols["oi"]]) if "oi" in cols and row[cols["oi"]] else None
    return bar_from_ohlcv(symbol, start, 1, o, h, low, c, volume, oi)


def _dedupe(bars: list[Bar]) -> list[Bar]:
    out: list[Bar] = []
    for bar in bars:
        if out and out[-1].start == bar.start:
            out[-1] = bar  # keep the last row for a duplicated minute
        else:
            out.append(bar)
    return out


def split_warmup(bars: list[Bar], warmup_days: int) -> tuple[list[Bar], list[Bar]]:
    """Split time-sorted bars into the first ``warmup_days`` sessions and the rest."""
    days = sorted({ist_day(b.start) for b in bars})
    if warmup_days <= 0 or not days:
        return [], bars
    cutoff = days[min(warmup_days, len(days)) - 1]
    return [b for b in bars if ist_day(b.start) <= cutoff], [b for b in bars if ist_day(b.start) > cutoff]


class ReplayFeed:
    name = "replay"
    needs_wall_clock = False

    def __init__(self, files: dict[str, str | Path], speed: float = 60.0, warmup_days: int = 2) -> None:
        if not files:
            raise ValueError("ReplayFeed needs at least one SYMBOL=path.csv")
        if speed <= 0:
            raise ValueError("speed must be positive")
        self.symbols = list(files)
        self.speed = speed
        all_bars = sorted((b for s, p in files.items() for b in load_csv(p, s)), key=lambda b: (b.start, b.symbol))
        self._warmup, self._live = split_warmup(all_bars, warmup_days)
        self._closed = False

    async def history(self) -> list[Bar]:
        return list(self._warmup)

    async def stream(self) -> AsyncIterator[FeedEvent]:
        delay = 60.0 / self.speed
        current: int | None = None
        for bar in self._live:
            if self._closed:
                return
            if current is not None and bar.start != current:
                yield Heartbeat(current + 60)
                if delay > 0.0005:
                    await asyncio.sleep(delay)
            current = bar.start
            yield bar
        if current is not None:
            yield Heartbeat(current + 60)

    async def close(self) -> None:
        self._closed = True
