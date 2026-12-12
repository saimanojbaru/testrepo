from dataclasses import replace

from obscan.bars import (
    BarHistory,
    Resampler,
    TickAggregator,
    bar_from_ohlcv,
    combine,
    estimate_split,
)
from obscan.config import NSE_CLOSE_MIN, NSE_OPEN_MIN
from obscan.models import Tick
from tests.helpers import bar, ts


def make_agg() -> TickAggregator:
    return TickAggregator("TEST", NSE_OPEN_MIN, NSE_CLOSE_MIN)


def test_ticks_build_one_minute_bar_and_close_on_next_minute():
    agg = make_agg()
    assert agg.on_tick(Tick("TEST", ts(0, 9, 15, 1), 100.0, cum_volume=500)) == []
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 20), 101.0, cum_volume=600))
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 40), 99.5, cum_volume=650))
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 59), 100.5, cum_volume=700))
    closed = agg.on_tick(Tick("TEST", ts(0, 9, 16, 2), 100.6, cum_volume=710))
    assert len(closed) == 1
    b = closed[0]
    assert (b.start, b.open, b.high, b.low, b.close) == (ts(0, 9, 15), 100.0, 101.0, 99.5, 100.5)
    # first cumulative reading is only a baseline: 600-500 + 650-600 + 700-650
    assert b.volume == 200


def test_quote_rule_classifies_aggressor_side():
    agg = make_agg()
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 1), 100.0, qty=10, bid=99.95, ask=100.0))  # at ask: buy
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 2), 99.95, qty=30, bid=99.95, ask=100.0))  # at bid: sell
    b = agg.current()
    assert b.buy_volume == 10 and b.sell_volume == 30


def test_tick_rule_used_without_quotes_and_repeats_last_side():
    agg = make_agg()
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 1), 100.0, qty=4))   # unknown: split
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 2), 100.5, qty=10))  # uptick: buy
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 3), 100.5, qty=6))   # unchanged: previous side
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 4), 100.0, qty=8))   # downtick: sell
    b = agg.current()
    assert b.buy_volume == 2 + 10 + 6
    assert b.sell_volume == 2 + 8


def test_mid_quote_trades_compare_to_midpoint():
    agg = make_agg()
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 1), 100.3, qty=5, bid=100.0, ask=100.5))
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 2), 100.1, qty=7, bid=100.0, ask=100.5))
    b = agg.current()
    assert b.buy_volume == 5 and b.sell_volume == 7


def test_cumulative_volume_reset_on_new_day_is_a_baseline():
    agg = make_agg()
    agg.on_tick(Tick("TEST", ts(0, 15, 29, 1), 100.0, cum_volume=90_000))
    agg.on_tick(Tick("TEST", ts(0, 15, 29, 30), 100.0, cum_volume=91_000))
    closed = agg.on_tick(Tick("TEST", ts(1, 9, 15, 1), 101.0, cum_volume=300))
    assert closed[0].volume == 1000
    assert agg.current().volume == 0


def test_ticks_outside_session_and_late_ticks_are_ignored():
    agg = make_agg()
    assert agg.on_tick(Tick("TEST", ts(0, 9, 10), 100.0)) == []
    assert agg.current() is None
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 5), 100.0))
    closed = agg.flush(ts(0, 9, 16, 3), grace=2)
    assert len(closed) == 1
    assert agg.on_tick(Tick("TEST", ts(0, 9, 15, 50), 120.0)) == []  # late tick for a closed bar
    assert agg.current() is None


def test_flush_waits_for_grace_period():
    agg = make_agg()
    agg.on_tick(Tick("TEST", ts(0, 9, 15, 5), 100.0))
    assert agg.flush(ts(0, 9, 16, 1), grace=2) == []
    assert len(agg.flush(ts(0, 9, 16, 2), grace=2)) == 1


def test_resampler_emits_on_last_minute_of_bucket():
    rs = Resampler("TEST", 5, NSE_OPEN_MIN, NSE_CLOSE_MIN)
    minutes = [bar(ts(0, 9, 15 + i), 100 + i, 101 + i, 99 + i, 100.5 + i, v=10) for i in range(5)]
    outputs = [rs.on_bar(m) for m in minutes]
    assert outputs[:4] == [[], [], [], []]
    b = outputs[4][0]
    assert (b.start, b.tf, b.open, b.high, b.low, b.close, b.volume) == (ts(0, 9, 15), 5, 100, 105, 99, 104.5, 50)


def test_resampler_closes_incomplete_bucket_on_gap_and_flush():
    rs = Resampler("TEST", 5, NSE_OPEN_MIN, NSE_CLOSE_MIN)
    rs.on_bar(bar(ts(0, 9, 15), 100, 101, 99, 100))
    out = rs.on_bar(bar(ts(0, 9, 21), 100, 102, 99, 101))  # skipped 9:16-9:20 entirely
    assert len(out) == 1 and out[0].start == ts(0, 9, 15)
    assert rs.partial().start == ts(0, 9, 20)
    assert rs.flush(ts(0, 9, 25, 1), grace=2) == []
    assert rs.flush(ts(0, 9, 25, 2), grace=2)[0].start == ts(0, 9, 20)


def test_resampler_sixty_minute_bars_anchor_to_session_open_and_cap_at_close():
    rs = Resampler("TEST", 60, NSE_OPEN_MIN, NSE_CLOSE_MIN)
    assert rs.on_bar(bar(ts(0, 9, 15), 1, 1, 1, 1)) == []
    assert rs.partial().start == ts(0, 9, 15)
    rs2 = Resampler("TEST", 60, NSE_OPEN_MIN, NSE_CLOSE_MIN)
    out = rs2.on_bar(bar(ts(0, 15, 29), 1, 1, 1, 1))  # last minute of the 15:15 bucket
    assert out and out[0].start == ts(0, 15, 15)


def test_one_minute_resampler_is_passthrough():
    rs = Resampler("TEST", 1, NSE_OPEN_MIN, NSE_CLOSE_MIN)
    b = bar(ts(0, 9, 15), 1, 2, 0.5, 1.5)
    assert rs.on_bar(b) == [b]


def test_combine_merges_partial_with_forming_minute():
    partial = replace(bar(ts(0, 9, 15), 100, 102, 99, 101, v=10), tf=5)
    forming = bar(ts(0, 9, 17), 101, 103, 100.5, 102.5, v=4)
    merged = combine(partial, forming, 5, NSE_OPEN_MIN)
    assert (merged.open, merged.high, merged.low, merged.close, merged.volume) == (100, 103, 99, 102.5, 14)
    fresh = combine(None, forming, 5, NSE_OPEN_MIN)
    assert fresh.start == ts(0, 9, 15) and fresh.tf == 5
    assert combine(partial, None, 5, NSE_OPEN_MIN) is partial


def test_estimate_split_uses_close_location():
    assert estimate_split(100, 110, 100, 110, 1000) == (1000, 0)
    assert estimate_split(100, 110, 100, 100, 1000) == (0, 1000)
    assert estimate_split(100, 110, 100, 105, 1000) == (500, 500)
    assert estimate_split(100, 100, 100, 100, 10) == (5, 5)
    assert estimate_split(100, 110, 100, 105, 0) == (0, 0)
    b = bar_from_ohlcv("X", 0, 1, 100, 110, 100, 107.5, 100)
    assert round(b.buy_volume) == 75 and round(b.delta) == 50


def test_bar_history_indexing_and_clipping():
    h = BarHistory(3)
    for i in range(5):
        h.append(bar(ts(0, 9, 15 + i), i, i, i, i))
    assert (h.first_index, h.last_index, len(h)) == (2, 4, 3)
    assert h.get(3).open == 3
    assert [b.open for b in h.slice(0, 10)] == [2, 3, 4]
    assert h.slice(4, 3) == []
    assert [b.open for b in h.tail(2)] == [3, 4]
    assert h.tail(0) == []
    try:
        h.get(1)
    except IndexError:
        pass
    else:
        raise AssertionError("expected IndexError")
