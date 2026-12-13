"""Warm-up data: the history cache on disk and the corporate-action cut."""

import gzip
import os
import time
from datetime import date

from obscan.feeds.cache import KEEP_DAYS, HistoryCache
from obscan.quality import (
    JUMP,
    LIQUIDITY_FLOOR_CR,
    SUSPECT_GAP,
    daily_turnover_cr,
    jump_text,
    liquidity,
    suspect_gaps,
    trim_jumps,
)
from tests.helpers import BASE_DAY, bar, ts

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


def test_a_truncated_or_garbled_cache_file_is_a_miss_and_is_fetched_again(tmp_path):
    cache = HistoryCache(tmp_path, "kite")
    cache.save("SBIN", START, END, bars_for("SBIN", [800.0 + i % 7 for i in range(300)]))
    (path,) = list((tmp_path / "kite").iterdir())
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])  # cut short (a crash mid-write): gzip raises EOFError
    assert cache.load("SBIN", START, END) is None
    path.write_bytes(data[:10] + bytes(len(data) - 10))  # deflate stream zeroed: zlib.error
    assert cache.load("SBIN", START, END) is None
    assert cache.stats() == {"hits": 0, "misses": 2}


def test_a_corporate_action_entered_in_the_calendar_cuts_even_a_small_jump():
    before = bars_for("ITC", [400.0, 401.0], day=0)
    after = bars_for("ITC", [365.0, 366.0], day=1)  # a 1:10 bonus: about -9%, well below JUMP
    history = before + after
    kept, cuts = trim_jumps(history)
    assert kept is history and cuts == []
    kept, cuts = trim_jumps(history, forced={"ITC": BASE_DAY + 1, "SBIN": BASE_DAY + 1})
    assert kept == after
    (cut,) = cuts
    assert cut["symbol"] == "ITC" and cut["reason"] == "calendar" and cut["dropped"] == 2
    assert "calendar" in jump_text(cut) and "2 earlier minutes" in jump_text(cut)
    assert trim_jumps(history, forced={"ITC": BASE_DAY + 5})[0] is history  # an ex-date still ahead: no cut


def test_large_overnight_gaps_below_the_cut_are_reported_not_cut():
    assert SUSPECT_GAP == 0.08
    itc = bars_for("ITC", [400.0], day=0) + bars_for("ITC", [365.0], day=1)       # -8.8%: check for a bonus
    sbin = bars_for("SBIN", [800.0], day=0) + bars_for("SBIN", [790.0], day=1)    # -1.3%: normal
    tmpv = bars_for("TMPV", [700.0], day=0) + bars_for("TMPV", [400.0], day=1)    # cut anyway: not repeated here
    nifty = bars_for("NIFTY", [26000.0], day=0) + bars_for("NIFTY", [23000.0], day=1)
    history = sorted(itc + sbin + tmpv + nifty, key=lambda b: (b.start, b.symbol))
    gaps = suspect_gaps(history)
    assert [(g["symbol"], g["move_pct"]) for g in gaps] == [("ITC", -8.8)]
    assert "calendar" in gaps[0]["text"]


def test_daily_turnover_and_the_liquidity_flags():
    thin = [bar(ts(d, 9, 15 + i), 500.0, 501.0, 499.0, 500.0, 20_000, symbol="THIN") for d in (0, 1) for i in range(5)]
    deep = [bar(ts(d, 9, 15 + i), 21_000.0, 21_010.0, 20_990.0, 21_000.0, 50_000, symbol="DEEP")
            for d in (0, 1) for i in range(5)]
    index = [bar(ts(0, 9, 15), 26_000.0, 26_010.0, 25_990.0, 26_000.0, 0, symbol="NIFTY")]
    today = [bar(ts(2, 9, 15), 500.0, 501.0, 499.0, 500.0, 99_000_000, symbol="THIN")]  # today is still forming
    turnover = daily_turnover_cr(thin + deep + index + today, today=BASE_DAY + 2)
    # THIN: 5 minutes x 20,000 shares x Rs 500 = Rs 5 crore a day. DEEP: 5 x 50,000 x Rs 21,000 = Rs 525 crore.
    assert turnover == {"THIN": 5.0, "DEEP": 525.0}
    flags = liquidity(5.0, 500.0)
    assert flags["adtv_cr"] == 5.0 and flags["tick"] == 0.05 and flags["tick_bps"] == 1.0
    assert flags["flags"] == [f"turnover ₹5 cr a day, below ₹{LIQUIDITY_FLOOR_CR:,.0f} cr"]
    coarse = liquidity(525.0, 21_000.0)  # a Rs 5 tick on a Rs 21,000 stock: 2.4 bps a fill
    assert coarse["flags"] == ["tick ₹5.00 = 2.4 bps of the price"]
    assert liquidity(None, 500.0)["flags"] == [] and liquidity(525.0, None)["tick"] is None


def test_a_tile_without_a_price_for_two_minutes_in_market_hours_is_stale():
    from obscan.config import ScannerConfig
    from obscan.feeds.simulator import SimulatedFeed
    from obscan.runtime import STALE_SEC, IdleFeed, Runtime

    feed = SimulatedFeed(symbols=["SBIN"], seed=3, warmup_days=0)
    rt = Runtime(IdleFeed(["SBIN"]), ScannerConfig(), 0)
    bars = feed.bars(1)
    for b in bars[: len(bars) // 2]:  # the morning, up to about midday
        rt.process(b)
    last = rt.scanner.engines["SBIN"].last_ts
    rt._latest_tick_ts = last  # the feed's ticks set the exchange clock
    for age, stale in ((60, False), (STALE_SEC + 1, True)):
        rt.exchange_now = lambda age=age: last + age
        tile = next(t for t in rt.pulse_message()["tiles"] if t["symbol"] == "SBIN")
        assert tile["stale"] is stale and tile["age"] == age
