"""The trade log behind the Board and the Research tab, and the live random-entry control."""

from __future__ import annotations

import json
import os
import stat

import pytest

from obscan import tradelog
from obscan.control import ControlBook
from obscan.evaluate import EvalConfig, simulate_trade
from obscan.journal import Journal, day_name
from obscan.models import Bar, Direction
from obscan.timeutil import ist_day
from obscan.tradelog import DayLog, TradeIndex, group, join, read_trade_rows, trade_record
from tests.helpers import bar, ts

OPEN, CLOSE = 9 * 60 + 15, 15 * 60 + 30


def plan_alert(at, symbol="SBIN", grade="A", practice=False, **extra):
    return {"symbol": symbol, "ts": at, "kind": "zone_touched", "plan": f"Grade {grade} · stop 99.00", "grade": grade,
            "tier": "high", "why": "w", "direction": "bull", "zone_id": "z", "tf": 1, "entry": 100.0, "stop": 99.0,
            "target": 102.0, "risk_bps": 100.0, "checks": {"time": True}, "practice": practice,
            "costs": {"edge_r": 0.146, "rows": {"options": {"cost_r": 0.2, "net_r": -0.054}}},
            "option": {"key": "K", "label": "SBIN 100 CE", "lot": 100, "risk_lot": 1000, "cost_r": 0.25, "iv": 18.0},
            **extra}


# ----- joining a plan's rows -----------------------------------------------------------------------------------
def test_join_puts_each_plans_rows_together_by_stock_and_time():
    a1, a2 = plan_alert(ts(0, 13, 41)), plan_alert(ts(0, 13, 41), symbol="INFY")
    rows = group([
        {**a1, "kind": "alert"}, {**a2, "kind": "alert"},
        {"kind": "alert", "symbol": "SBIN", "ts": ts(0, 13, 42), "text": "a sweep"},         # not a plan: left out
        {"kind": "outcome", "symbol": "SBIN", "alert_ts": ts(0, 13, 41), "r": 2.0, "outcome": "win",
         "exit_ts": ts(0, 14, 0)},
        {"kind": "option_outcome", "symbol": "INFY", "alert_ts": ts(0, 13, 41), "r": None, "error": "no quote"},
        {"kind": "control", "symbol": "SBIN", "alert_ts": ts(0, 13, 41), "n": 2, "mean_r": 0.5, "rs": [1.0, 0.0],
         "days": [1, 2]},
        {"kind": "option_entry", "symbol": "SBIN", "alert_ts": ts(0, 13, 41), "ask": 2.04, "spread": 0.04, "at": 5},
    ])
    trades = join(rows)
    assert [t["symbol"] for t in trades] == ["INFY", "SBIN"]
    infy, sbin = trades
    assert infy["outcome"] is None and infy["option_result"]["error"] == "no quote" and infy["control"] is None
    assert sbin["outcome"]["r"] == 2.0 and sbin["control"]["mean_r"] == 0.5 and sbin["entry_quote"]["ask"] == 2.04
    assert sbin["net_r"] == {"options": -0.054} and sbin["day"] == day_name(ts(0, 13, 41))


def test_read_trade_rows_parses_only_plan_lines(tmp_path):
    j = Journal(tmp_path)
    j.write("alert", ts(0, 13, 41), plan_alert(ts(0, 13, 41)))
    j.write("alert", ts(0, 13, 42), {"symbol": "X", "ts": ts(0, 13, 42), "text": 'quoted "plan":"x" inside text'})
    j.write("outcome", ts(0, 14, 0), {"symbol": "SBIN", "alert_ts": ts(0, 13, 41), "r": 1.0})
    j.write("session", ts(0, 9, 0), feed="upstox")
    path = tmp_path / f"{day_name(ts(0, 9, 0))}.jsonl"
    with path.open("a") as fh:
        fh.write('{"kind":"outcome","cut sh')
    rows = read_trade_rows(path)
    assert [r["kind"] for r in rows] == ["alert", "outcome"] and rows[0]["symbol"] == "SBIN"
    assert read_trade_rows(tmp_path / "missing.jsonl") == []


def test_the_day_log_keeps_today_only():
    log = DayLog()
    log.add("alert", plan_alert(ts(0, 13, 41)))
    log.add("alert", {"symbol": "X", "ts": ts(0, 13, 42), "kind": "zone_touched"})  # no plan
    log.add("digest", {"ts": ts(0, 13, 43)})
    assert [t["symbol"] for t in log.trades()] == ["SBIN"]
    log.add("outcome", {"symbol": "SBIN", "alert_ts": ts(1, 10, 0), "r": 1.0})     # a new day starts a new log
    assert log.trades() == [] and log.rows["outcome"]
    log.add("alert", plan_alert(ts(0, 15, 0)))                                       # an older day is ignored
    assert log.rows["alert"] == []


# ----- the index of past days ----------------------------------------------------------------------------------
def test_the_index_parses_each_day_once_and_keeps_it_private(tmp_path, monkeypatch):
    j = Journal(tmp_path)
    j.write("alert", ts(0, 13, 41), plan_alert(ts(0, 13, 41)))
    j.write("outcome", ts(0, 14, 0), {"symbol": "SBIN", "alert_ts": ts(0, 13, 41), "r": 2.0, "outcome": "win",
                                      "exit_ts": ts(0, 14, 0)})
    j.write("alert", ts(1, 13, 41), plan_alert(ts(1, 13, 41)))  # today: not in the index
    calls = []
    real = tradelog.read_trade_rows
    monkeypatch.setattr(tradelog, "read_trade_rows", lambda p: calls.append(p) or real(p))
    index = TradeIndex(j)
    today = day_name(ts(1, 9, 0))
    first = index.trades(today)
    assert [t["day"] for t in first] == [day_name(ts(0, 9, 0))] and first[0]["outcome"]["r"] == 2.0
    saved = tmp_path / "research" / f"{day_name(ts(0, 9, 0))}.json"
    assert saved.is_file() and stat.S_IMODE(os.stat(saved).st_mode) == 0o600
    assert index.trades(today) == first and len(calls) == 1               # the memory cache
    assert TradeIndex(j).trades(today) == first and len(calls) == 1       # the file, after a restart
    j.write("outcome", ts(0, 15, 0), {"symbol": "INFY", "alert_ts": ts(0, 13, 0), "r": -1.0})
    assert len(index.trades(today)) == 1 and len(calls) == 2              # the day changed: parsed again
    (tmp_path / f"{day_name(ts(0, 9, 0))}.jsonl").unlink()                # the journal pruned it
    assert index.trades(today) == [] and not saved.exists()


def test_a_stale_or_broken_index_file_is_rebuilt(tmp_path):
    j = Journal(tmp_path)
    j.write("alert", ts(0, 13, 41), plan_alert(ts(0, 13, 41)))
    index_file = tmp_path / "research" / f"{day_name(ts(0, 9, 0))}.json"
    index_file.parent.mkdir()
    index_file.write_text("{not json")
    assert len(TradeIndex(j).trades("9999-01-01")) == 1
    data = json.loads(index_file.read_text())
    data["v"] = 0
    index_file.write_text(json.dumps(data))
    assert len(TradeIndex(j).trades("9999-01-01")) == 1 and json.loads(index_file.read_text())["v"] == 1


# ----- the live control ----------------------------------------------------------------------------------------
def _day_bars(day, symbol="SBIN", start=(13, 35), n=120, base=100.0, step=0.05):
    out = []
    for k in range(n):
        h, m = divmod(start[0] * 60 + start[1] + k, 60)
        px = base + step * k * (1 if day % 2 else -1)
        out.append(bar(ts(day, h, m), px, px + 0.4, px - 0.4, px + step / 2, symbol=symbol))
    return out


def test_the_control_is_the_evaluators_trade_at_the_same_minute_on_each_past_day():
    book = ControlBook(OPEN, CLOSE)
    days = {d: _day_bars(d) for d in (1, 2, 3)}
    for d in (1, 2, 3, 4):
        for b in days.get(d, _day_bars(d)):
            book.on_bar(b)
    alert = {"symbol": "SBIN", "ts": ts(4, 13, 41), "entry": 100.0, "stop": 99.0, "direction": "bull", "grade": "A"}
    row = book.control(alert)
    cfg = EvalConfig()
    expected = []
    for d in (3, 2, 1):  # newest first; today (day 4) is never its own control
        bars = days[d]
        i = next(k for k, b in enumerate(bars) if b.start == ts(d, 13, 40))  # the bar that touched, a minute earlier
        entry = bars[i].close
        stop, target = entry * 0.99, entry * 1.02
        _, r, _ = simulate_trade(bars, i, Direction.BULL, entry, stop, target, cfg, CLOSE, False)
        expected.append(round(r, 3))
    assert row["rs"] == pytest.approx(expected) and row["n"] == 3
    assert row["days"] == [ist_day(ts(d, 12, 0)) for d in (3, 2, 1)]
    assert row["mean_r"] == pytest.approx(sum(expected) / 3, abs=1e-4) and row["risk_frac"] == pytest.approx(0.01)


def test_the_control_skips_days_without_that_minute_and_bad_plans():
    book = ControlBook(OPEN, CLOSE)
    for b in _day_bars(1, start=(14, 0)):
        book.on_bar(b)                                   # day 1 starts at 14:00: no 13:40 bar
    for b in _day_bars(2):
        book.on_bar(b)
    book.on_bar(bar(ts(2, 8, 0), 1, 1, 1, 1, symbol="SBIN"))       # before the open: ignored
    book.on_bar(bar(ts(2, 13, 40), 1, 1, 1, 1, tf=5, symbol="SBIN"))  # not a minute bar: ignored
    alert = {"symbol": "SBIN", "ts": ts(3, 13, 41), "entry": 100.0, "stop": 99.0, "direction": "bull"}
    row = book.control(alert)
    assert row["n"] == 1 and row["days"] == [book.sessions("SBIN")[-1]]
    assert book.control({**alert, "stop": 100.0}) is None and book.control({**alert, "direction": "?"}) is None
    assert book.control({**alert, "symbol": "NONE"})["n"] == 0 and book.control({**alert, "symbol": "NONE"})[
        "mean_r"] is None


def test_the_control_book_keeps_a_bounded_number_of_sessions():
    book = ControlBook(OPEN, CLOSE, max_days=3)
    for d in range(6):
        book.on_bar(Bar("SBIN", ts(d, 10, 0), 1, 1.0, 1.0, 1.0, 1.0))
    assert len(book.sessions("SBIN")) == 4 and book.sessions("SBIN")[0] == book.sessions("SBIN")[-1] - 3


def test_trade_record_without_rows_is_still_a_trade():
    t = trade_record(plan_alert(ts(0, 13, 41), option=None, costs=None))
    assert t["option"] is None and t["outcome"] is None and t["net_r"] == {} and t["edge_r"] is None


# ----- the guard: the Board and the Research tab never change an alert -----------------------------------------
RESEARCH_MODULES = {"board", "review", "control", "tradelog"}


def test_nothing_on_the_alert_path_imports_the_research_modules_even_indirectly():
    from pathlib import Path

    from tests.test_flow import ALERT_ROOTS, _imports

    pkg = Path(__file__).resolve().parents[1] / "obscan"
    todo, reached = list(ALERT_ROOTS), set()
    while todo:
        name = todo.pop()
        path = pkg / f"{name}.py"
        if name in reached or not path.exists():
            continue
        reached.add(name)
        todo.extend(_imports(path))
    assert set(ALERT_ROOTS) <= reached
    assert not reached & RESEARCH_MODULES, sorted(reached & RESEARCH_MODULES)
    assert RESEARCH_MODULES <= _imports(pkg / "runtime.py") | _imports(pkg / "controller.py")  # the check can see


def test_alerts_are_identical_with_and_without_the_board_and_research_tabs():
    from obscan.config import ScannerConfig
    from obscan.feeds.simulator import SimulatedFeed
    from obscan.live import index_extras
    from obscan.runtime import IdleFeed, Runtime

    symbols = ["NIFTY", "HDFCBANK", "RELIANCE", "SBIN", "INFY", "TCS", "ICICIBANK", "AXISBANK"]
    bars = SimulatedFeed(symbols=symbols, extras=index_extras(symbols), seed=5, warmup_days=0).bars(4)
    seen_with: list[dict] = []
    seen_without: list[dict] = []
    with_tabs = Runtime(IdleFeed(symbols), ScannerConfig(), 0, sinks=[seen_with.append])
    without = Runtime(IdleFeed(symbols), ScannerConfig(), 0, sinks=[seen_without.append])
    without.controls.on_bar = lambda _bar: None       # no control book,
    without.controls.control = lambda _alert: None    # no control trades,
    without.today.add = lambda _kind, _row: None      # and no day log
    boards = 0
    for i, b in enumerate(bars):
        with_tabs.process(b)
        without.process(b)
        if i % 1500 == 0:
            boards += len(with_tabs.board_message()["rows"]) >= 0  # read, as the tab would, while alerts are made
    plans = [a for a in seen_with if a.get("plan")]
    assert len(seen_with) > 50 and plans and seen_with == seen_without and boards > 3
    assert with_tabs.today.rows["alert"] or with_tabs.today.day > 0
    assert without.today.trades() == [] and with_tabs.controls.sessions("SBIN")
