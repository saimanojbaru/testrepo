"""Warm-up data: the history cache on disk and the corporate-action cut."""

import gzip
import os
import time
from datetime import date

from obscan.feeds.cache import KEEP_DAYS, HistoryCache
from obscan.quality import JUMP, jump_text, trim_jumps
from tests.helpers import bar, ts

START, END = date(2026, 12, 1), date(2026, 12, 11)


def bars_for(symbol, closes, day=0):
    return [bar(ts(day, 9, 15 + i), c, c + 1, c - 1, c, symbol=symbol) for i, c in enumerate(closes)]


def test_cache_round_trip_keeps_every_field(tmp_path):
    cache = HistoryCache(tmp_path, "kite")
    original = bars_for("M&M", [100.0, 101.5, 99.25])
    assert cache.load("M&M", START, END) is None
    cache.save("M&M", START, END, original)
    assert cache.load("M&M", START, END) == original
    assert cache.load("M_M", START, END) is None  # a look-alike name never shares a file
    assert cache.load("M&M", START, date(2026, 12, 12)) is None  # a new day is a miss, not a stale hit
    assert cache.stats() == {"hits": 1, "misses": 3}


def test_a_broken_cache_file_is_a_miss_not_an_error(tmp_path):
    cache = HistoryCache(tmp_path, "upstox")
    cache.save("SBIN", START, END, bars_for("SBIN", [800.0]))
    (path,) = list((tmp_path / "upstox").iterdir())
    path.write_bytes(b"not gzip")
    assert cache.load("SBIN", START, END) is None
    with gzip.open(path, "wt") as fh:
        fh.write('{"v": 99, "symbol": "SBIN", "bars": []}')
    assert cache.load("SBIN", START, END) is None


def test_old_cache_files_are_pruned(tmp_path):
    now = time.time()
    cache = HistoryCache(tmp_path, "kite", clock=lambda: now)
    cache.save("OLD", START, END, [])
    cache.save("NEW", START, END, [])
    old = next(p for p in (tmp_path / "kite").iterdir() if p.name.startswith("OLD"))
    stamp = now - (KEEP_DAYS + 1) * 86400
    os.utime(old, (stamp, stamp))
    assert cache.prune() == 1 and [p.name[:3] for p in (tmp_path / "kite").iterdir()] == ["NEW"]
    assert HistoryCache(tmp_path / "missing", "kite").prune() == 0


def test_cache_save_failure_does_not_raise(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    HistoryCache(blocker, "kite").save("SBIN", START, END, bars_for("SBIN", [1.0]))  # folder cannot be made


def test_an_overnight_jump_cuts_the_stocks_earlier_history():
    before = bars_for("TMPV", [700.0, 702.0], day=0)
    after = bars_for("TMPV", [400.0, 401.0], day=1)        # opened about -43%: a demerger
    steady = bars_for("SBIN", [800.0, 801.0], day=0) + bars_for("SBIN", [805.0], day=1)
    index = bars_for("NIFTY", [26000.0], day=0) + bars_for("NIFTY", [20000.0], day=1)  # indices are never cut
    history = sorted(before + after + steady + index, key=lambda b: (b.start, b.symbol))
    kept, jumps = trim_jumps(history)
    assert [b for b in kept if b.symbol == "TMPV"] == after
    assert len([b for b in kept if b.symbol == "SBIN"]) == 3 and len([b for b in kept if b.symbol == "NIFTY"]) == 2
    (jump,) = jumps
    assert jump["symbol"] == "TMPV" and jump["dropped"] == 2 and jump["move_pct"] < -JUMP * 100
    assert "split, bonus or demerger" in jump_text(jump) and "2 earlier minutes" in jump_text(jump)


def test_no_jump_leaves_history_untouched():
    history = bars_for("SBIN", [800.0, 801.0], day=0) + bars_for("SBIN", [840.0], day=1)  # +5%: a normal gap
    kept, jumps = trim_jumps(history)
    assert kept is history and jumps == []
