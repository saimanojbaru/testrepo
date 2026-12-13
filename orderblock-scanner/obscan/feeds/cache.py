"""Finished sessions' 1-minute bars kept on disk, so a restart fetches only today's bars.

Every settings change restarts the engine, and the warm-up otherwise asks the broker for the
whole window again (one or two requests per symbol, rate-limited). Only days before today are
stored; today's bars are always fetched fresh. A file is keyed by feed, symbol and window, so a
new day or a different warm-up length is a miss, never a stale hit, and files older than
``KEEP_DAYS`` are deleted. A broken or unreadable file is a miss too (a file cut short by a crash,
a garbled stream that fails gzip's checksum, a different format), and the bars are fetched again:
the cache can only save time, never change what the engine sees. The files hold public market
data only (no login, no account data), in the app's private storage, and are not encrypted.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import re
import time
import zlib
from collections.abc import Callable
from datetime import date
from pathlib import Path

from ..models import Bar

log = logging.getLogger(__name__)

KEEP_DAYS = 3
FORMAT = 1


class HistoryCache:
    def __init__(self, folder: Path | str, feed: str, clock: Callable[[], float] = time.time) -> None:
        self.folder = Path(folder) / feed
        self._clock = clock
        self.hits = 0
        self.misses = 0

    def _path(self, symbol: str, start: date, end: date) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", symbol)[:40]
        digest = hashlib.sha256(symbol.encode()).hexdigest()[:8]  # "M&M" and "M_M" never share a file
        return self.folder / f"{safe}-{digest}-{start.isoformat()}-{end.isoformat()}.json.gz"

    def load(self, symbol: str, start: date, end: date) -> list[Bar] | None:
        path = self._path(symbol, start, end)
        try:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                data = json.load(fh)
            if data.get("v") != FORMAT or data.get("symbol") != symbol:
                raise ValueError("unexpected cache file")
            bars = [Bar(symbol, int(r[0]), 1, *map(float, r[1:8])) for r in data["bars"]]
        except FileNotFoundError:
            self.misses += 1
            return None
        except (OSError, EOFError, zlib.error, ValueError, KeyError, TypeError, IndexError) as exc:
            log.warning("history cache: ignoring %s (%s)", path.name, exc)
            self.misses += 1
            return None
        self.hits += 1
        return bars

    def save(self, symbol: str, start: date, end: date, bars: list[Bar]) -> None:
        path = self._path(symbol, start, end)
        rows = [[b.start, b.open, b.high, b.low, b.close, b.volume, b.buy_volume, b.sell_volume] for b in bars]
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            with gzip.open(tmp, "wt", encoding="utf-8") as fh:
                json.dump({"v": FORMAT, "symbol": symbol, "bars": rows}, fh, separators=(",", ":"))
            os.replace(tmp, path)
        except OSError as exc:  # a full disk must not stop the scanner
            log.warning("history cache: could not save %s (%s)", path.name, exc)

    def prune(self) -> int:
        """Delete files older than ``KEEP_DAYS``; returns how many went."""
        if not self.folder.is_dir():
            return 0
        cutoff = self._clock() - KEEP_DAYS * 86400
        gone = 0
        for path in self.folder.iterdir():
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    gone += 1
            except OSError:
                continue
        return gone

    def stats(self) -> dict[str, int]:
        return {"hits": self.hits, "misses": self.misses}
