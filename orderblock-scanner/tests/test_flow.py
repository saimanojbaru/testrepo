"""The Flow tab's engine: traded value, relative volume, delta and heavy minutes per stock, each index's
move split into its top five and the rest, the risk strip, and the guard that none of it changes an alert."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from obscan.drivers import HOUR_MIN, PriceBook
from obscan.flow import (
    ACTIVE_DELTA,
    ACTIVE_RVOL,
    BASELINE_DAYS,
    CRORE,
    HEAVY_X,
    MIN_BASELINE_DAYS,
    OPEN_EACH_MIN,
    SLOT_MIN,
    FlowBook,
    index_flow,
    is_active,
    risk_items,
    traded_value,
)
from obscan.models import Bar, Tick
from obscan.priority import OPTION_IV_CEILING
from tests.helpers import ts

OPEN, CLOSE = 9 * 60 + 15, 15 * 60 + 30


def minute_bar(day: int, minute: int, volume: float = 1000.0, buy: float | None = None, price: float = 100.0,
               symbol: str = "AAA", tf: int = 1) -> Bar:
    """A 1-minute bar ``minute`` minutes after 09:15 on session ``day``."""
    start = ts(day, 9, 15) + minute * 60
    buy_v = volume / 2 if buy is None else buy
    return Bar(symbol, start, tf, price, price + 1, price - 1, price, volume, buy_v, volume - buy_v)


def feed_days(book: FlowBook, days: int, minutes: int = 60, volume: float = 1000.0) -> None:
    for d in range(days):
        for m in range(minutes):
            book.on_bar(minute_bar(d, m, volume))


# ----- per stock ---------------------------------------------------------------------------------------
def test_relative_volume_is_today_against_the_median_of_past_sessions_by_the_same_minute():
    book = FlowBook(OPEN, CLOSE)
    feed_days(book, BASELINE_DAYS)
    for m in range(30):
        book.on_bar(minute_bar(BASELINE_DAYS, m, 2000.0))
    stats = book.stats("AAA")
    assert stats["rvol"] == pytest.approx(2.0) and stats["baseline_days"] == BASELINE_DAYS and stats["minute"] == 29


def test_one_loud_day_in_the_baseline_does_not_hide_today():
    book = FlowBook(OPEN, CLOSE)
    for d in range(BASELINE_DAYS):
        for m in range(30):
            book.on_bar(minute_bar(d, m, 10_000.0 if d == 2 else 1000.0))  # a results day among five
    for m in range(30):
        book.on_bar(minute_bar(BASELINE_DAYS, m, 2000.0))
    assert book.stats("AAA")["rvol"] == pytest.approx(2.0)  # the median, not the mean (which would say 0.71)


def test_too_few_past_sessions_give_no_relative_volume_and_no_heavy_minutes():
    book = FlowBook(OPEN, CLOSE)
    feed_days(book, MIN_BASELINE_DAYS - 1)
    book.on_bar(minute_bar(MIN_BASELINE_DAYS - 1, 0, 50_000.0, buy=50_000.0))
    stats = book.stats("AAA")
    assert stats["rvol"] is None and stats["baseline_days"] == MIN_BASELINE_DAYS - 1
    assert stats["heavy_minutes"] == 0 and stats["delta"] == 1.0


def test_heavy_minutes_need_five_times_the_usual_volume_and_count_buy_minus_sell_value():
    book = FlowBook(OPEN, CLOSE)
    feed_days(book, BASELINE_DAYS)
    day = BASELINE_DAYS
    book.on_bar(minute_bar(day, 0, 1000.0 * (HEAVY_X - 0.5), buy=4000.0))       # 4.5x: not heavy
    book.on_bar(minute_bar(day, 1, 1000.0 * HEAVY_X, buy=4000.0, price=200.0))   # 5x: heavy, 3,000 net bought
    book.on_bar(minute_bar(day, 2, 1000.0 * HEAVY_X * 2, buy=1000.0))           # 10x: heavy, 8,000 net sold
    stats = book.stats("AAA")
    typical = (201 + 199 + 200) / 3
    net = 3000 * typical + (-8000) * 100.0
    assert stats["heavy_minutes"] == 2 and stats["heavy_cr"] == pytest.approx(round(net / CRORE, 2))


def test_the_first_minutes_are_measured_against_the_same_minute_on_past_days_not_their_slot():
    # The open trades several times the rest of its 15-minute slot every day. Against the slot's median, a normal
    # 09:15 read as heavy on 36% of stock-days (held-out stocks, one year); each opening minute now has its own.
    book = FlowBook(OPEN, CLOSE)
    busy_open = 8000.0
    for d in range(BASELINE_DAYS):
        for m in range(SLOT_MIN * 2):
            book.on_bar(minute_bar(d, m, busy_open if m == 0 else 1000.0))
    day = BASELINE_DAYS
    book.on_bar(minute_bar(day, 0, busy_open, buy=8000.0))                      # a usual open: 8x its slot, not heavy
    assert book.stats("AAA")["heavy_minutes"] == 0
    book.on_bar(minute_bar(day, 1, 1000.0 * HEAVY_X, buy=5000.0))               # minute 1 has a 1,000 usual: heavy
    book.on_bar(minute_bar(day, OPEN_EACH_MIN, 1000.0 * HEAVY_X, buy=5000.0))   # past the opening minutes: slot rule
    assert book.stats("AAA")["heavy_minutes"] == 2


def test_an_unusual_open_is_still_heavy_against_the_usual_open():
    book = FlowBook(OPEN, CLOSE)
    for d in range(BASELINE_DAYS):
        for m in range(SLOT_MIN):
            book.on_bar(minute_bar(d, m, 8000.0 if m == 0 else 1000.0))
    book.on_bar(minute_bar(BASELINE_DAYS, 0, 8000.0 * HEAVY_X, buy=40_000.0))
    stats = book.stats("AAA")
    assert stats["heavy_minutes"] == 1 and stats["heavy_cr"] > 0


def test_delta_is_buy_minus_sell_over_all_volume_today():
    book = FlowBook(OPEN, CLOSE)
    book.on_bar(minute_bar(0, 0, 1000.0, buy=900.0))
    book.on_bar(minute_bar(0, 1, 1000.0, buy=300.0))
    assert book.stats("AAA")["delta"] == pytest.approx((1200 - 800) / 2000)


def test_the_book_reads_only_watched_stocks_minutes_in_the_session_and_each_minute_once():
    book = FlowBook(OPEN, CLOSE)
    book.on_bar(minute_bar(0, 0, symbol="NIFTY"))           # an index has no volume to read
    book.on_bar(minute_bar(0, 0, tf=5))                     # only 1-minute bars
    book.on_bar(minute_bar(0, -5))                          # before the open
    book.on_bar(minute_bar(0, CLOSE - OPEN))                # at the close
    assert book.stats("NIFTY") is None and book.stats("AAA") is None and book.value("AAA") is None
    bar = minute_bar(0, 3)
    book.on_bar(bar)
    book.on_bar(bar)                                        # the warm-up's last bar and the first live one
    book.on_bar(minute_bar(0, 2))                           # older than what was counted
    assert book.value("AAA") == pytest.approx(100.0 * 1000)


def test_traded_value_prefers_the_exchange_figure_and_resets_each_day():
    prices, book = PriceBook(), FlowBook(OPEN, CLOSE)
    book.on_bar(minute_bar(0, 0, 1000.0))
    assert traded_value("AAA", book, prices) == pytest.approx(100_000.0)  # the bars' typical price x volume
    prices.on_tick(Tick("AAA", ts(0, 9, 20), 101.0, cum_volume=5000.0, atp=100.5))
    assert traded_value("AAA", book, prices) == pytest.approx(502_500.0)  # the exchange's average price x volume
    prices.on_tick(Tick("AAA", ts(1, 9, 15, 30), 102.0))
    assert prices.feed_value("AAA") is None


def test_the_price_book_keeps_an_hour_of_minutes_for_the_hour_window():
    prices = PriceBook()
    for m in range(HOUR_MIN + 30):
        prices.on_tick(Tick("AAA", ts(0, 9, 15) + m * 60, 100.0 + m))
    now = prices.now_minute
    assert prices.ago("AAA", now, HOUR_MIN) == pytest.approx(100.0 + 29)


def test_active_needs_both_thresholds():
    assert is_active(ACTIVE_RVOL + 0.1, ACTIVE_DELTA + 0.01) and is_active(2.0, -0.4)
    assert not is_active(ACTIVE_RVOL, 0.9) and not is_active(3.0, ACTIVE_DELTA) and not is_active(None, 0.5)
    assert not is_active(2.0, None)


# ----- the runtime's Flow message ----------------------------------------------------------------------
def practice_runtime(days: int = 6):
    from obscan.config import ScannerConfig
    from obscan.feeds.simulator import SimulatedFeed
    from obscan.live import index_extras
    from obscan.runtime import IdleFeed, Runtime

    symbols = ["NIFTY", "BANKNIFTY", "HDFCBANK", "RELIANCE", "SBIN", "INFY", "TCS", "ICICIBANK"]
    feed = SimulatedFeed(symbols=symbols, extras=index_extras(symbols), seed=11, warmup_days=0)
    rt = Runtime(IdleFeed(symbols), ScannerConfig(), 60)
    for b in feed.bars(days):
        rt.process(b)
    return rt


@pytest.fixture(scope="module")
def flow_msg():
    rt = practice_runtime()
    return rt, rt.flow_message()


def test_flow_message_has_stocks_indices_volatility_and_the_risk_strip(flow_msg):
    rt, msg = flow_msg
    assert msg["type"] == "flow" and msg["practice"] is rt.practice and "not a tested signal" in msg["note"]
    assert "no edge" in msg["active_test"] and "SE" in msg["active_test"]  # the flag carries its sample and SE
    assert "size not direction" in msg["rvol_test"] and "does not say which way" in msg["rvol_test"]
    stocks = msg["stocks"]
    assert {r["symbol"] for r in stocks} == {"HDFCBANK", "RELIANCE", "SBIN", "INFY", "TCS", "ICICIBANK"}
    values = [r["value_cr"] for r in stocks]
    assert values == sorted(values, reverse=True) and all(v > 0 for v in values)
    assert all(r["baseline_days"] == BASELINE_DAYS and r["rvol"] > 0 for r in stocks)
    assert all(-1 <= r["delta"] <= 1 and r["value_source"] == "bars" for r in stocks)  # bars carry no average price
    assert all(r["active"] == is_active(r["rvol"], r["delta"]) for r in stocks)
    assert msg["volatility"]["state"] in ("calm", "normal", "elevated", "stressed")
    assert [i["key"] for i in msg["risk"]] == ["stale", "gaps", "cuts", "thin", "iv", "vol"]
    assert msg["core"] == []


def test_index_flow_splits_the_move_into_its_top_five_and_the_rest(flow_msg):
    rt, msg = flow_msg
    nifty = msg["indices"]["NIFTY"]
    assert nifty["coverage"] == pytest.approx(1.0) and len(nifty["top"]) == 5
    assert nifty["top_points"] + nifty["rest_points"] == pytest.approx(nifty["points"], abs=0.02)
    assert nifty["points"] == pytest.approx(nifty["actual"], abs=max(2.0, abs(nifty["actual"]) * 0.02))
    tops = [abs(m["points"]) for m in nifty["top"]]
    assert tops == sorted(tops, reverse=True)
    assert 0 <= nifty["value_breadth"] <= 1 and 0 < nifty["value_coverage"] <= 1
    assert 0 <= nifty["concentration"] <= 1 and nifty["up"] + nifty["down"] + nifty["flat"] == 50
    assert sum(s["day"] for s in nifty["sectors"]) == pytest.approx(nifty["points"], abs=0.1)
    assert all({"sector", "day", "hour", "m15", "n"} <= set(s) for s in nifty["sectors"])
    assert index_flow(rt.prices, rt.flow, "NOPE") is None


def test_core_symbols_come_from_the_notification_settings():
    from obscan.priority import NotifyPrefs, Router

    rt = practice_runtime(days=1)
    rt.routers = {"phone": Router(NotifyPrefs(core=frozenset({"SBIN", "TCS"}))),
                  "telegram": Router(NotifyPrefs(core=frozenset({"INFY"})))}
    assert rt.flow_message()["core"] == ["INFY", "SBIN", "TCS"]


# ----- the risk strip ------------------------------------------------------------------------------------
def test_risk_strip_collects_what_is_flagged_elsewhere_and_says_where_a_tap_goes():
    options = {"SBIN": {"liquidity": "thin", "iv": 31.0}, "INFY": {"liquidity": "ok", "iv": 12.0},
               "TCS": {"liquidity": "thin", "iv": OPTION_IV_CEILING}}
    vol = {"vix": 21.5, "state": "elevated"}
    items = {i["key"]: i for i in risk_items(["AAA", "BBB"], 1, 0, options, vol)}
    assert items["stale"]["text"] == "2 stale" and items["stale"]["go"] == "health" and items["stale"]["warn"]
    assert items["gaps"]["text"] == "1 gap in 30 min" and items["gaps"]["warn"]
    assert items["cuts"]["text"] == "0 corporate-action cuts" and not items["cuts"]["warn"]
    assert items["thin"]["text"] == "2 thin contracts" and items["thin"]["go"] == "SBIN"
    assert items["iv"]["symbols"] == ["SBIN", "TCS"] and items["iv"]["go"] == "SBIN"
    assert items["vol"]["go"] == "vol" and items["vol"]["warn"] and "21.5" in items["vol"]["text"]
    calm = {i["key"]: i for i in risk_items([], 0, 0, {}, None)}
    assert "vol" not in calm and not any(i["warn"] for i in calm.values())
    assert calm["thin"]["go"] is None and calm["iv"]["text"] == f"0 contracts at IV {OPTION_IV_CEILING:.0f}%+"


# ----- the guard: Flow never changes an alert --------------------------------------------------------
def test_alerts_are_identical_with_and_without_the_flow_tab():
    from obscan.config import ScannerConfig
    from obscan.feeds.simulator import SimulatedFeed
    from obscan.live import index_extras
    from obscan.runtime import IdleFeed, Runtime

    symbols = ["NIFTY", "HDFCBANK", "RELIANCE", "SBIN", "INFY", "TCS", "ICICIBANK", "AXISBANK"]
    bars = SimulatedFeed(symbols=symbols, extras=index_extras(symbols), seed=5, warmup_days=0).bars(4)
    seen_with: list[dict] = []
    seen_without: list[dict] = []
    with_flow = Runtime(IdleFeed(symbols), ScannerConfig(), 0, sinks=[seen_with.append])
    without = Runtime(IdleFeed(symbols), ScannerConfig(), 0, sinks=[seen_without.append])
    without.flow.on_bar = lambda _bar: None  # the Flow book never fed
    for i, b in enumerate(bars):
        with_flow.process(b)
        without.process(b)
        if i % 2000 == 0:
            with_flow.flow_message()  # and read, as the tab would, while alerts are being made
    assert len(seen_with) > 50 and seen_with == seen_without
    assert with_flow.flow.stats("SBIN") is not None and without.flow.stats("SBIN") is None


FLOW_MODULES = {"flow", "chain", "volatility", "vix_history"}
ALERT_ROOTS = ("engine", "insights", "priority", "journal", "protocol", "options", "optwatch", "evaluate",
               "calibrate", "evidence", "quality", "costs")


def _imports(path: Path) -> set[str]:
    """The obscan modules ``path`` imports, at any depth in the file (function-level imports too)."""
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[1] for a in node.names if a.name.startswith("obscan.")}
        elif isinstance(node, ast.ImportFrom):
            if node.level == 1 and node.module:
                out.add(node.module.split(".")[0])
            elif node.level == 1:
                out |= {a.name for a in node.names}
            elif node.level == 0 and node.module and node.module.startswith("obscan."):
                out.add(node.module.split(".")[1])
    return out


def test_nothing_on_the_alert_path_imports_the_flow_modules_even_indirectly():
    pkg = Path(__file__).resolve().parents[1] / "obscan"
    todo, reached = list(ALERT_ROOTS), set()
    while todo:
        name = todo.pop()
        path = pkg / f"{name}.py"
        if name in reached or not path.exists():  # a subpackage (feeds) or a non-module name
            continue
        reached.add(name)
        todo.extend(_imports(path))
    assert set(ALERT_ROOTS) <= reached  # every root is a real module: a rename must not empty this test
    assert not reached & FLOW_MODULES, sorted(reached & FLOW_MODULES)
    assert {"flow", "chain"} <= _imports(pkg / "runtime.py") | _imports(pkg / "controller.py")  # the check can see
