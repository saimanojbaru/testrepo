"""Index drivers: fitted weights, points per member and sector, breadth, and how they reach the app."""

from __future__ import annotations

import random

import pytest

from obscan import drivers
from obscan.drivers import Basket, Member, PriceBook, compute
from obscan.index_members import BASKETS, FITTED
from obscan.index_weights import estimate, nnls, render
from obscan.indices import INDEX_SYMBOLS
from obscan.models import Bar, Tick
from obscan.timeutil import day_start_utc

DAY = 20_800  # an IST day number (a weekday in December 2026)
OPEN = day_start_utc(DAY) + 555 * 60  # 09:15 IST


def _bar(symbol: str, start: int, close: float) -> Bar:
    return Bar(symbol, start, 1, close, close, close, close)


# ----- the shipped table ---------------------------------------------------------------------
def test_every_index_has_a_basket_that_explains_it() -> None:
    assert list(BASKETS) == list(INDEX_SYMBOLS)
    for index, (r2, level, members) in BASKETS.items():
        assert r2 > 0.9, index
        assert level > 1000
        shares = [share for _, _, share in members]
        assert shares == sorted(shares, reverse=True)
        assert 0.85 < sum(shares) < 1.1, index
        assert all(k > 0 for _, k, _ in members)
    assert FITTED.startswith("2026-")


def test_member_lookups() -> None:
    assert "HDFCBANK" in drivers.member_symbols()
    places = dict(drivers.weights_of("HDFCBANK"))
    assert {"NIFTY", "BANKNIFTY", "SENSEX"} <= set(places)
    assert drivers.weights_of("NOT-A-STOCK") == []
    assert drivers.basket("NOPE") is None
    b = drivers.basket("NIFTY")
    m = b.members[0]
    assert b.price_at_fit(m) == pytest.approx(m.share * b.level / m.k)


# ----- live arithmetic -----------------------------------------------------------------------
BASKET = Basket("TEST", (Member("AAA", 2.0, 0.5), Member("BBB", 1.0, 0.3), Member("CCC", 4.0, 0.2)),
                0.999, 1000.0, "2026-12-11")


def test_points_breadth_and_sectors() -> None:
    refs = {"AAA": (100.0, 105.0), "BBB": (200.0, 190.0), "CCC": (50.0, 50.0)}
    d = compute(BASKET, refs, "day", actual=0.5)
    assert d.points == pytest.approx(2 * 5 - 10 + 0)
    assert (d.up, d.down, d.flat) == (1, 1, 1)
    caps = {"AAA": 210.0, "BBB": 190.0, "CCC": 200.0}
    assert d.up_weight == pytest.approx(caps["AAA"] / sum(caps.values()))
    assert d.coverage == 1.0
    assert [c.symbol for c in d.members] == ["AAA", "BBB", "CCC"]
    assert d.concentration == 0.0  # the members cancel out: no move to concentrate
    out = d.as_dict()
    assert out["adding"][0]["symbol"] == "AAA" and out["dragging"][0]["symbol"] == "BBB"
    assert out["actual"] == 0.5


def test_concentration_and_partial_coverage() -> None:
    refs = {"AAA": (100.0, 110.0), "BBB": (200.0, 201.0)}  # CCC has no price yet
    d = compute(BASKET, refs)
    assert d.points == pytest.approx(21.0)
    assert d.concentration == pytest.approx(1.0)
    big = Basket("BIG", tuple(Member(f"S{i}", 1.0, 0.2) for i in range(5)), 1.0, 100.0, "x")
    mixed = compute(big, {"S0": (10, 14), "S1": (10, 13), "S2": (10, 12), "S3": (10, 11), "S4": (10, 1)})
    assert mixed.points == pytest.approx(1.0)
    assert mixed.concentration == pytest.approx(9 / 10)  # bounded, though the net move is small
    assert d.coverage == pytest.approx(0.8)
    assert {s for s, _, _ in d.sectors} == {"OTHER"}
    empty = compute(BASKET, {})
    assert empty.points == 0 and empty.coverage == 0 and empty.as_dict()["adding"] == []


def test_price_book_previous_close_and_recent_window() -> None:
    book = PriceBook()
    yesterday = day_start_utc(DAY - 1) + 900 * 60
    book.on_bar(_bar("AAA", yesterday, 99.0))
    book.on_bar(Bar("AAA", yesterday, 5, 1, 1, 1, 1))  # higher timeframes are ignored
    for minute in range(30):
        book.on_bar(_bar("AAA", OPEN + minute * 60, 100.0 + minute))
    assert book.prev["AAA"] == 99.0
    assert book.last["AAA"] == 129.0
    assert book.ago("AAA", book.now_minute, 15) == 114.0
    assert book.ago("ZZZ", book.now_minute, 15) is None
    book.on_tick(Tick("AAA", OPEN + 30 * 60 + 5, 131.0, prev_close=98.5))
    assert book.prev["AAA"] == 98.5 and book.last["AAA"] == 131.0
    fresh = PriceBook()
    fresh.on_tick(Tick("BBB", OPEN + 61, 10.0))
    fresh.on_tick(Tick("BBB", OPEN + 125, 11.0))
    assert fresh.ago("BBB", fresh.now_minute, 15) == 10.0  # younger than the window: since the first print


def test_snapshot_reports_both_windows_and_member_places() -> None:
    nifty = drivers.basket("NIFTY")
    book = PriceBook()
    prev_level = nifty.level
    book.on_tick(Tick("NIFTY", OPEN, prev_level, prev_close=prev_level))
    for i, m in enumerate(nifty.members):
        px = nifty.price_at_fit(m)
        book.on_tick(Tick(m.symbol, OPEN, px, prev_close=px))
        book.on_tick(Tick(m.symbol, OPEN + 1200, px * (1.01 if i % 3 else 0.99)))
    level = prev_level + sum(m.k * (book.last[m.symbol] - book.prev[m.symbol]) for m in nifty.members)
    book.on_tick(Tick("NIFTY", OPEN + 1200, level))
    out, places = drivers.snapshot(book)
    day = out["NIFTY"]["day"]
    assert day["points"] == pytest.approx(level - prev_level, abs=0.05)
    assert day["actual"] == pytest.approx(level - prev_level, abs=0.05)
    assert day["coverage"] == pytest.approx(1.0)
    assert out["NIFTY"]["15m"]["window"] == "15m"
    assert out["NIFTY"]["fitted"] == FITTED
    top = nifty.members[0].symbol
    assert places[top][0]["index"] in BASKETS


# ----- fitting -------------------------------------------------------------------------------
def test_nnls_keeps_weights_non_negative() -> None:
    k = nnls([[2.0, 0.0], [0.0, 1.0]], [4.0, -3.0])
    assert k == pytest.approx([2.0, 0.0])
    assert nnls([[0.0]], [1.0]) == [0.0]


def _synthetic(days: int = 6, seed: int = 4) -> tuple[list[Bar], dict[str, float]]:
    rng = random.Random(seed)
    true_k = {"AAA": 3.0, "BBB": 1.5, "CCC": 0.5}
    px = {"AAA": 1000.0, "BBB": 800.0, "CCC": 3000.0, "NOISE": 500.0}
    bars: list[Bar] = []
    for d in range(days):
        start = day_start_utc(DAY - days + d) + 555 * 60
        for minute in range(120):
            for s in px:
                px[s] *= 1 + rng.gauss(0, 0.001)
            t = start + minute * 60
            level = sum(true_k[s] * px[s] for s in true_k) + rng.gauss(0, 0.05)
            bars.extend(_bar(s, t, round(p, 2)) for s, p in px.items())
            bars.append(_bar("IDX", t, round(level, 2)))
    return bars, true_k


def test_estimate_recovers_the_basket_and_drops_non_members() -> None:
    bars, true_k = _synthetic()
    fit = estimate("IDX", bars, ["AAA", "BBB", "CCC", "NOISE", "MISSING"], last_days=5)
    assert set(fit.k) == set(true_k)
    for s, k in true_k.items():
        assert fit.k[s] == pytest.approx(k, rel=0.01)
    assert fit.r2 > 0.999
    assert sum(fit.shares.values()) == pytest.approx(1.0, abs=0.01)
    assert fit.samples == 5 * 7  # 15-minute samples within each 2-hour test session
    source = render([fit])
    space: dict = {}
    exec(compile(source, "index_members", "exec"), space)  # noqa: S102 - our own generated module
    r2, level, members = space["BASKETS"]["IDX"]
    assert r2 == pytest.approx(fit.r2, abs=1e-4) and members[0][0] == max(fit.shares, key=fit.shares.get)


def test_estimate_refuses_thin_or_missing_data() -> None:
    bars, _ = _synthetic(days=1)
    with pytest.raises(ValueError, match="no 1-minute bars"):
        estimate("NOPE", bars, ["AAA"])
    with pytest.raises(ValueError, match="no bars for any candidate"):
        estimate("IDX", bars, ["ZZZ"])
    with pytest.raises(ValueError, match="too little data"):
        estimate("IDX", bars[: 5 * 40], ["AAA", "BBB", "CCC", "NOISE"])


# ----- feeds: previous close and lightly subscribed members ------------------------------------
def test_feeds_report_the_previous_close() -> None:
    import struct

    from obscan.feeds import kite, upstox
    from obscan.feeds import protowire as pw

    ltpc = pw.enc_double(1, 101.0) + pw.enc_varint(2, OPEN * 1000) + pw.enc_double(4, 99.5)
    tick = upstox.feed_to_tick("X", pw.parse(pw.enc_bytes(1, ltpc)), 0)
    assert tick.prev_close == 99.5
    no_cp = upstox.feed_to_tick("X", pw.parse(pw.enc_bytes(1, pw.enc_double(1, 5.0))), 0)
    assert no_cp.prev_close is None
    quote = struct.pack(">IIIIIIIIIII", 2953217, 380000, 1, 1, 777, 0, 0, 0, 0, 0, 375050)
    index = struct.pack(">IIIIIIII", 256265, 2600000, 0, 0, 0, 2590000, 0, OPEN)
    assert kite.packet_to_tick(kite.parse_packet(quote), "TCS", OPEN).prev_close == 3750.5
    assert kite.packet_to_tick(kite.parse_packet(index), "NIFTY", OPEN).prev_close == 25900.0
    assert kite.packet_to_tick(kite.parse_packet(struct.pack(">II", 1, 5)), "Y", OPEN).prev_close is None


def test_resolvers_skip_unknown_optional_members() -> None:
    from obscan.feeds import kite, upstox_rest
    from obscan.net import BrokerError
    from tests.fakes import FakeHttp, gz_json

    master = [{"segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": s, "instrument_key": f"NSE_EQ|{s}"}
              for s in ("RELIANCE", "HDFCBANK")]
    http = FakeHttp({"NSE.json.gz": gz_json(master)})
    got = upstox_rest.resolve_instruments(http, ["NIFTY"], ["HDFCBANK", "GONE", "BANKNIFTY"])
    assert got == {"HDFCBANK": "NSE_EQ|HDFCBANK", "NIFTY": "NSE_INDEX|Nifty 50"}
    with pytest.raises(BrokerError):
        upstox_rest.resolve_instruments(http, ["GONE"], ["HDFCBANK"])
    csv = b"instrument_token,exchange_token,tradingsymbol,name\n341249,1,HDFCBANK,HDFC BANK\n256265,2,NIFTY 50,N\n"
    tokens = kite.resolve_tokens(FakeHttp({"/instruments/NSE": csv}), "k", "t", ["NIFTY"], ["HDFCBANK", "GONE"])
    assert tokens == {"HDFCBANK": 341249, "NIFTY": 256265}


def test_live_feeds_subscribe_members_lightly_and_skip_their_history() -> None:
    import asyncio
    import json

    from obscan.feeds import kite, upstox
    from tests.fakes import FakeHttp, FakeSocket, gz_json, socket_factory

    master = [{"segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": s, "instrument_key": f"NSE_EQ|{s}"}
              for s in ("RELIANCE", "HDFCBANK")]
    http = FakeHttp({"NSE.json.gz": gz_json(master), "/historical-candle/": {"status": "success",
                                                                             "data": {"candles": []}}})
    feed = upstox.UpstoxFeed("tok", ["RELIANCE"], http=http, ws_factory=socket_factory([]),
                             extras=["HDFCBANK", "RELIANCE"])
    assert feed.symbols == ["RELIANCE"] and feed.extras == ["HDFCBANK"]
    asyncio.run(feed.history())
    assert not any("HDFCBANK" in c[1] for c in http.calls)
    sock = FakeSocket("u", {}, None, None, None, None, [])
    feed._on_open(sock)
    modes = [json.loads(m)["data"] for m, _ in sock.sent]
    assert modes == [{"mode": "full", "instrumentKeys": ["NSE_EQ|RELIANCE"]},
                     {"mode": "ltpc", "instrumentKeys": ["NSE_EQ|HDFCBANK"]}]

    csv = b"instrument_token,exchange_token,tradingsymbol,name\n738561,1,RELIANCE,R\n341249,2,HDFCBANK,H\n"
    kfeed = kite.KiteFeed("k", "t", ["RELIANCE"], http=FakeHttp({"/instruments/NSE": csv,
                          "/instruments/historical/": {"status": "success", "data": {"candles": []}}}),
                          ws_factory=socket_factory([]), extras=["HDFCBANK"])
    asyncio.run(kfeed.history())
    ksock = FakeSocket("u", {}, None, None, None, None, [])
    kfeed._on_open(ksock)
    sent = [json.loads(m) for m, _ in ksock.sent]
    assert sent[0] == {"a": "subscribe", "v": [738561, 341249]}
    assert sent[1:] == [{"a": "mode", "v": ["full", [738561]]}, {"a": "mode", "v": ["quote", [341249]]}]


def test_make_feed_adds_the_watched_indices_members() -> None:
    from obscan.live import index_extras, make_feed
    from obscan.settings import Settings

    extras = index_extras(["BANKNIFTY", "HDFCBANK"])
    assert "HDFCBANK" not in extras and "ICICIBANK" in extras
    assert set(extras) <= {m.symbol for m in drivers.basket("BANKNIFTY").members}
    assert index_extras(["RELIANCE"]) == []
    feed = make_feed(Settings(symbols=("NIFTY", "RELIANCE")))
    assert feed.symbols == ["NIFTY", "RELIANCE"] and "HDFCBANK" in feed.extras
    off = make_feed(Settings(symbols=("NIFTY", "RELIANCE"), index_members=False))
    assert off.extras == []
    assert "INDIAVIX" not in feed.extras  # the practice feed has no India VIX: the Flow tab shows the bundled close


def test_real_brokers_also_stream_india_vix() -> None:
    from obscan.live import make_feed
    from obscan.settings import Settings
    from tests.fakes import FakeHttp
    from tests.helpers import ts

    now = ts(4, 10, 0)
    for broker in ("upstox", "kite"):
        settings = Settings(feed=broker, symbols=("RELIANCE",), index_members=False).with_auth(
            broker, api_key="k", access_token="t", token_time=now - 60)
        assert make_feed(settings, FakeHttp(), now=now).extras == ["INDIAVIX"]


# ----- runtime, Telegram, settings, CLI --------------------------------------------------------
def _practice_runtime():
    from obscan.config import ScannerConfig
    from obscan.feeds.simulator import SimulatedFeed
    from obscan.live import index_extras
    from obscan.runtime import IdleFeed, Runtime

    symbols = ["NIFTY", "BANKNIFTY", "HDFCBANK", "RELIANCE"]
    feed = SimulatedFeed(symbols=symbols, extras=index_extras(symbols), seed=11, warmup_days=0)
    rt = Runtime(IdleFeed(symbols), ScannerConfig(), 60)
    for b in feed.bars(2):
        rt.process(b)
    return rt


def test_pulse_carries_drivers_on_index_tiles_and_weights_on_stock_tiles() -> None:
    rt = _practice_runtime()
    pulse = rt.pulse_message()
    assert {t["symbol"] for t in pulse["tiles"]} == {"HDFCBANK", "RELIANCE"}  # members priced, not tiled
    nifty = next(t for t in pulse["indices"] if t["symbol"] == "NIFTY")
    day = nifty["drivers"]["day"]
    assert day["coverage"] == pytest.approx(1.0)
    assert day["points"] == pytest.approx(day["actual"], abs=max(2.0, abs(day["actual"]) * 0.02))
    rows = day["adding"] + day["dragging"]
    assert rows and all(r["watched"] == (r["symbol"] in {"HDFCBANK", "RELIANCE"}) for r in rows)
    assert [m["index"] for m in nifty["moves_with"]] == ["SENSEX", "FINNIFTY"]
    hdfc = next(t for t in pulse["tiles"] if t["symbol"] == "HDFCBANK")
    assert {r["index"] for r in hdfc["in_index"]} >= {"NIFTY", "BANKNIFTY"}
    weights = [r["weight"] for r in hdfc["in_index"]]
    assert weights == sorted(weights, reverse=True) and weights[0] > 0.15  # heaviest first


def test_member_ticks_feed_the_drivers_without_creating_tiles() -> None:
    rt = _practice_runtime()
    ts = rt.prices.latest + 30
    rt.process(Tick("ICICIBANK", ts, 1500.0, prev_close=1490.0))
    rt.flush_dirty()  # an unwatched member must not reach the per-symbol pushes
    assert rt.prices.last["ICICIBANK"] == 1500.0 and "ICICIBANK" not in rt.scanner.engines


def test_drivers_command() -> None:
    from tests.test_telegram import make_bot, message

    bot, _ = make_bot(_practice_runtime())
    text = bot.handle_update(message("/drivers banknifty"))
    lines = text.splitlines()
    assert lines[0].startswith("BANKNIFTY ") and "pts" in lines[0] and "today" in lines[0]
    assert lines[1].startswith("Breadth ") and "of weight rising" in lines[1]
    assert any(line.startswith("Sectors: BANK") or line.startswith("Sectors: PSU BANK") for line in lines)
    assert "last 15 min" in bot.handle_update(message("/drivers 15m"))
    assert bot.handle_update(message("/drivers")).startswith("NIFTY ")
    assert bot.handle_update(message("/drivers bogus")).startswith("Usage: /drivers [NIFTY | BANKNIFTY]")
    assert "/drivers" in bot.handle_update(message("/help"))


def test_format_drivers_flags_thin_coverage() -> None:
    from obscan.telegram import format_drivers

    d = compute(BASKET, {"AAA": (100.0, 101.0)}, "day").as_dict()
    text = format_drivers("TEST", d, None)
    assert "Prices for 50% of the index weight so far." in text and "Dragging" not in text


def test_index_members_setting_round_trips() -> None:
    from dataclasses import asdict

    from obscan.settings import Settings, apply_update, from_dict, public_view

    assert Settings().index_members is True
    off = apply_update(Settings(), {"index_members": "false"})
    assert off.index_members is False and from_dict(asdict(off)).index_members is False
    assert apply_update(off, {"index_members": True}).index_members is True
    assert public_view(off, 0)["index_members"] is False


def test_weights_command_writes_the_table(tmp_path, capsys) -> None:
    from obscan.__main__ import main
    from obscan.feeds.replay import save_csv

    bars, true_k = _synthetic()
    data = tmp_path / "data"
    for symbol in {b.symbol for b in bars}:
        name = "NIFTY" if symbol == "IDX" else symbol
        save_csv([Bar(name, b.start, 1, b.open, b.high, b.low, b.close) for b in bars if b.symbol == symbol],
                 data / f"{name}.csv")
    out = tmp_path / "members.py"
    main(["weights", "--dir", str(data), "--days", "5", "--out", str(out)])
    assert "NIFTY       R2 1.0000  3 members" in capsys.readouterr().out
    space: dict = {}
    exec(compile(out.read_text(), "members", "exec"), space)  # noqa: S102 - our own generated module
    assert {s for s, _, _ in space["BASKETS"]["NIFTY"][2]} == set(true_k)
    empty = tmp_path / "empty"
    empty.mkdir()
    save_csv(bars[:1], empty / "AAA.csv")
    with pytest.raises(SystemExit, match="no index files"):
        main(["weights", "--dir", str(empty)])


def _sq_loss(x: list[float], cols: list[list[float]], y: list[float]) -> float:
    return sum((yy - sum(xi * col[t] for xi, col in zip(x, cols, strict=True))) ** 2 for t, yy in enumerate(y))


def test_nnls_matches_brute_force_on_random_problems() -> None:
    import itertools

    from obscan.index_weights import _solve

    for seed in range(300):  # several of these need the active-set step back
        rng = random.Random(seed)
        n = 5
        cols = [[rng.gauss(0, 1) for _ in range(12)] for _ in range(n)]
        y = [rng.gauss(0, 1) for _ in range(12)]
        gram = [[sum(a * b for a, b in zip(ci, cj, strict=True)) for cj in cols] for ci in cols]
        rhs = [sum(a * b for a, b in zip(c, y, strict=True)) for c in cols]
        best = _sq_loss([0.0] * n, cols, y)
        for r in range(1, n + 1):
            for subset in itertools.combinations(range(n), r):
                z = _solve([[gram[i][j] for j in subset] for i in subset], [rhs[i] for i in subset])
                if all(v >= 0 for v in z):
                    x = [0.0] * n
                    for i, v in zip(subset, z, strict=True):
                        x[i] = v
                    best = min(best, _sq_loss(x, cols, y))
        got = nnls(gram, rhs)
        assert min(got) >= 0 and _sq_loss(got, cols, y) == pytest.approx(best, rel=1e-9, abs=1e-12)


def test_solver_edge_cases() -> None:
    from obscan.index_weights import _solve

    with pytest.raises(ArithmeticError):
        _solve([[0.0, 0.0], [0.0, 0.0]], [1.0, 1.0])
    bars, _ = _synthetic(days=3)
    gap = min(b.start for b in bars) + 15 * 60
    holes = [b for b in bars if not (b.symbol == "BBB" and b.start == gap)]  # BBB misses one sample
    fit = estimate("IDX", holes, ["AAA", "BBB", "CCC"], last_days=3)
    assert fit.r2 > 0.99 and fit.samples == 3 * 7 - 2
    mirror = [Bar("ANTI", b.start, 1, 1, 1, 1, 2000 - b.close) for b in bars if b.symbol == "AAA"]
    with pytest.raises(ValueError, match="no candidate carries any weight"):
        estimate("IDX", [*bars, *mirror], ["ANTI"], last_days=3)
