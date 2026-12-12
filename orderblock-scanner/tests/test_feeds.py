import asyncio
from datetime import datetime

import pytest

from obscan.feeds.kite import KiteFeed, normalize_kite_tick
from obscan.feeds.replay import ReplayFeed, load_csv, split_warmup
from obscan.feeds.simulator import SimulatedFeed
from obscan.models import Bar, Heartbeat, Tick
from obscan.timeutil import IST, fmt_ist, parse_timestamp, to_epoch
from tests.helpers import ts


def collect(agen, limit=None):
    async def run():
        out = []
        async for item in agen:
            out.append(item)
            if limit and len(out) >= limit:
                break
        return out
    return asyncio.run(run())


# ----- simulator ---------------------------------------------------------------------
def test_simulator_is_deterministic_and_in_session():
    a = SimulatedFeed(symbols=["X", "Y"], seed=4, warmup_days=0).bars(1)
    b = SimulatedFeed(symbols=["X", "Y"], seed=4, warmup_days=0).bars(1)
    assert a == b and len(a) > 600
    assert all(isinstance(x, Bar) and x.low <= min(x.open, x.close) for x in a)
    assert {fmt_ist(x.start) for x in a} >= {"09:15", "15:29"}


def test_simulator_skips_weekends_and_streams_ticks_with_heartbeats():
    feed = SimulatedFeed(symbols=["X"], seed=1, warmup_days=2, speed=1e9, live_days=1,
                         start_day=20457)  # 2026-01-04 is a Sunday
    history = asyncio.run(feed.history())
    days = sorted({fmt_ist(b.start, with_date=True)[:10] for b in history})
    assert days == ["2026-01-05", "2026-01-06"]
    events = collect(feed.stream())
    assert any(isinstance(e, Tick) for e in events)
    beats = [e for e in events if isinstance(e, Heartbeat)]
    assert len(beats) == 375
    asyncio.run(feed.close())


def test_simulator_validation():
    with pytest.raises(ValueError):
        SimulatedFeed(profile="bogus")
    with pytest.raises(ValueError):
        SimulatedFeed(speed=0)


# ----- replay / CSV ---------------------------------------------------------------------
def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return p


def test_load_csv_formats_and_dedupe(tmp_path):
    p = write(tmp_path, "a.csv",
              "Date,Open,High,Low,Close,Volume,OI\n"
              "2026-01-05 09:16:00,101,102,100,101.5,500,\n"
              "2026-01-05 09:15:00+05:30,100,101,99,100.5,1000,77\n"
              "2026-01-05 09:16:00,101,103,100,102,600,\n")
    bars = load_csv(p, "AAA")
    assert [b.start for b in bars] == [ts(4, 9, 15), ts(4, 9, 16)]
    assert bars[0].oi == 77 and bars[1].close == 102  # duplicate minute: last row wins
    assert bars[0].buy_volume + bars[0].sell_volume == 1000


def test_load_csv_epoch_and_errors(tmp_path):
    epoch = ts(4, 9, 15)
    text = f"timestamp,open,high,low,close\n{epoch},1,2,0.5,1.5\n{(epoch + 60) * 1000},1,2,0.5,1.5\n"
    p = write(tmp_path, "b.csv", text)
    assert [b.start for b in load_csv(p, "B")] == [epoch, epoch + 60]
    with pytest.raises(ValueError, match="missing"):
        load_csv(write(tmp_path, "c.csv", "timestamp,open,close\n1,1,1\n"), "C")
    with pytest.raises(ValueError, match=":2:"):
        load_csv(write(tmp_path, "d.csv", "timestamp,open,high,low,close\n2026-01-05 09:15,5,4,3,4.5\n"), "D")
    with pytest.raises(ValueError, match="empty"):
        load_csv(write(tmp_path, "e.csv", ""), "E")


def test_split_warmup_and_replay_stream(tmp_path):
    rows = ["timestamp,open,high,low,close,volume"]
    for day in (4, 5):
        for minute in range(3):
            rows.append(f"{ts(day, 9, 15 + minute)},100,101,99,100,10")
    p = write(tmp_path, "r.csv", "\n".join(rows) + "\n")
    warm, live = split_warmup(load_csv(p, "R"), 1)
    assert len(warm) == 3 and len(live) == 3
    assert split_warmup(load_csv(p, "R"), 0)[0] == []
    feed = ReplayFeed({"R": p}, speed=1e9, warmup_days=1)
    assert len(asyncio.run(feed.history())) == 3
    events = collect(feed.stream())
    assert [type(e).__name__ for e in events] == ["Bar", "Heartbeat", "Bar", "Heartbeat", "Bar", "Heartbeat"]
    with pytest.raises(ValueError):
        ReplayFeed({})
    with pytest.raises(ValueError):
        ReplayFeed({"R": p}, speed=-1)


def test_timestamp_parsing():
    assert parse_timestamp("1767240000") == 1767240000
    assert parse_timestamp("1767240000000") == 1767240000
    assert parse_timestamp("2026-01-01 09:15:00") == ts(0, 9, 15)
    assert parse_timestamp("2026-01-01T03:45:00+00:00") == ts(0, 9, 15)
    assert to_epoch(datetime(2026, 1, 1, 9, 15, tzinfo=IST)) == ts(0, 9, 15)
    for bad in ("", "yesterday"):
        with pytest.raises(ValueError):
            parse_timestamp(bad)


# ----- kite (with fakes: no network) ---------------------------------------------------------
def test_normalize_kite_tick_full_mode():
    stamp = datetime.fromtimestamp(ts(4, 10, 0))
    raw = {"instrument_token": 1, "last_price": 1402.5, "volume_traded": 123456, "oi": 0,
           "exchange_timestamp": stamp,
           "depth": {"buy": [{"price": 1402.4, "quantity": 10}], "sell": [{"price": 1402.5, "quantity": 3}]}}
    tick = normalize_kite_tick(raw, "RELIANCE")
    assert (tick.ts, tick.price, tick.cum_volume, tick.bid, tick.ask, tick.oi) == (
        ts(4, 10, 0), 1402.5, 123456.0, 1402.4, 1402.5, None)
    empty_depth = normalize_kite_tick({"last_price": 10, "depth": {"buy": [{"price": 0}], "sell": []}}, "X")
    assert empty_depth.bid is None and empty_depth.ask is None and empty_depth.cum_volume is None
    assert normalize_kite_tick({"instrument_token": 1}, "X") is None


class FakeKite:
    def instruments(self, exchange):
        return [{"tradingsymbol": "RELIANCE", "instrument_token": 738561}] if exchange == "NSE" else []

    def historical_data(self, token, from_dt, to_dt, interval):
        assert interval == "minute" and token == 738561
        return [{"date": datetime(2026, 1, 5, 9, 15, tzinfo=IST), "open": 1, "high": 2, "low": 0.5,
                 "close": 1.5, "volume": 100}]


class FakeTicker:
    MODE_FULL = "full"

    def __init__(self):
        self.subscribed, self.mode, self.closed = None, None, False

    def subscribe(self, tokens):
        self.subscribed = tokens

    def set_mode(self, mode, tokens):
        self.mode = mode

    def connect(self, threaded):
        self.on_connect(self, {})
        self.on_ticks(self, [{"instrument_token": 738561, "last_price": 1400.0,
                              "exchange_timestamp": datetime.fromtimestamp(ts(4, 9, 20))},
                             {"instrument_token": 999, "last_price": 5.0}])
        self.on_close(self, 1000, "bye")
        self.on_error(self, 1, "oops")

    def close(self):
        self.closed = True


def test_kite_feed_history_and_stream_with_fakes():
    ticker = FakeTicker()
    feed = KiteFeed("key", "token", ["NSE:RELIANCE"], client_factory=lambda k, t: FakeKite(),
                    ticker_factory=lambda k, t: ticker)
    assert feed.symbols == ["RELIANCE"]
    history = asyncio.run(feed.history())
    assert len(history) == 1 and history[0].symbol == "RELIANCE"

    async def first_tick():
        agen = feed.stream()
        tick = await agen.__anext__()
        await agen.aclose()
        await feed.close()
        return tick

    tick = asyncio.run(first_tick())
    assert tick.symbol == "RELIANCE" and tick.price == 1400.0
    assert ticker.subscribed == [738561] and ticker.mode == "full" and ticker.closed


def test_kite_feed_validation():
    with pytest.raises(ValueError, match="KITE_API_KEY"):
        KiteFeed("", "", ["NSE:X"], client_factory=lambda k, t: FakeKite())
    with pytest.raises(ValueError, match="NSE:RELIANCE"):
        KiteFeed("k", "t", ["RELIANCE"], client_factory=lambda k, t: FakeKite())
    feed = KiteFeed("k", "t", ["NSE:NOPE"], client_factory=lambda k, t: FakeKite())
    with pytest.raises(ValueError, match="unknown Kite instruments"):
        asyncio.run(feed.history())
