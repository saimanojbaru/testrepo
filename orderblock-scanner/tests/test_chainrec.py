"""The NIFTY option-chain recorder: which contracts each snapshot asks for, when it takes one, the CSV it writes and
keeps, the shadow bucket's fills taken from the same snapshot, and what the Signals tab and Telegram say about it."""

from __future__ import annotations

import asyncio
import csv
import io
import re
from dataclasses import replace
from datetime import date
from pathlib import Path

from obscan import chainrec
from obscan.chainrec import (
    COLUMNS,
    KEEP_FILES,
    OLD_COLUMNS,
    SOURCE_COLUMNS,
    ChainRecorder,
    Snapshot,
    band,
    file_name,
    lines,
    next_start,
    take,
)
from obscan.controller import Controller
from obscan.drivers import PriceBook
from obscan.feeds.base import Tick
from obscan.options import Contract, Quote, _depth_quote
from obscan.settings import SettingsStore
from obscan.strategydesk import Context, sample_message, strategies_text
from obscan.timeutil import day_start_utc
from tests.test_flow import _imports
from tests.test_news import ALERT_ROOTS


def day_of(y: int, m: int, d: int) -> int:
    return (date(y, m, d) - date(1970, 1, 1)).days


def at(hh: int, mm: int, day: int, ss: int = 0) -> int:
    return day_start_utc(day) + hh * 3600 + mm * 60 + ss


def close_of(day: int) -> int:
    return day_start_utc(day) + (15 * 60 + 30) * 60


MON, TUE, NEXT, FAR = day_of(2026, 12, 28), day_of(2026, 12, 29), day_of(2027, 1, 5), day_of(2027, 1, 12)
EVE, EXP = day_of(2027, 1, 4), day_of(2027, 1, 5)
SPOT = 26012.35
BANK_LEVEL, VIX_LEVEL = 59321.6, 13.42


class Desk:
    """Made-up NIFTY contracts and quotes: calls and puts at 25,000 to 27,000, priced from ``book`` ((kind, strike) ->
    (last, bid, ask)) or else from the distance to the money, NIFTY at ``index``, Bank Nifty at ``bank`` and India VIX
    at ``vix`` (None: the broker did not price it). Records each request's labels."""

    broker = "upstox"

    def __init__(self, *expiry_days: int) -> None:
        self.expiries = list(expiry_days)
        self.asked: list[list[str]] = []
        self.listed = 0
        self.fail = False
        self.index: float | None = SPOT
        self.bank: float | None = BANK_LEVEL
        self.vix: float | None = VIX_LEVEL
        self.now = 0
        self.unpriced: set[str] = set()
        self.book: dict[tuple[str, float], tuple[float, float, float]] = {}

    def contracts(self, underlying: str, spot: float, watched: set[str]) -> list[Contract]:
        self.listed += 1
        return [Contract(f"NSE_FO|{day}{kind}{strike}", underlying, kind, float(strike), close_of(day), 65,
                         f"NIFTY {strike} {kind} {day}")
                for day in self.expiries for kind in ("CE", "PE") for strike in range(25_000, 27_001, 50)]

    def quotes(self, contracts: list[Contract], spot: float, live: bool = False) -> dict[str, Quote]:
        assert live  # every snapshot is the quote at that moment, never a cached one
        if self.fail:
            raise OSError("broker down")
        self.asked.append([c.label for c in contracts])
        out = {}
        for c in contracts:
            if c.kind == "IDX":
                level = {"Nifty 50": self.index, "Nifty Bank": self.bank, "India VIX": self.vix}[c.label]
                if level is not None:
                    out[c.key] = Quote(level, None, None)
                continue
            if c.label in self.unpriced:
                continue
            inner = SPOT - c.strike if c.kind == "CE" else c.strike - SPOT
            price = round(max(inner, 0.0) + 40.0, 2)
            last, bid, ask = self.book.get((c.kind, c.strike), (price, round(price - 0.1, 2), round(price + 0.1, 2)))
            out[c.key] = Quote(last, bid, ask, oi=1_250_000.0, volume=6_500_000.0, ltt=self.now - 2, bid_qty=650.0,
                               ask_qty=975.0, bid_qty5=3_900.0, ask_qty5=4_550.0)
        return out


def rows_of(path: Path) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))


def test_each_snapshot_asks_for_13_strikes_both_kinds_of_the_two_nearest_weeklies() -> None:
    picked = band(Desk(TUE, NEXT, FAR).contracts("NIFTY", SPOT, set()), SPOT, at(10, 0, TUE))
    assert len(picked) == 13 * 2 * 2
    assert sorted({c.strike for c in picked}) == [25_700.0 + 50 * i for i in range(13)]  # 26,000 is nearest
    assert {c.expiry for c in picked} == {close_of(TUE), close_of(NEXT)}
    assert [(c.strike, c.kind) for c in picked[:2]] == [(25_700.0, "CE"), (25_700.0, "PE")]
    # An expiry trades until its 15:30: in at 15:30:00, gone a second later.
    assert {c.expiry for c in band(picked, SPOT, close_of(TUE))} == {close_of(TUE), close_of(NEXT)}
    assert {c.expiry for c in band(Desk(TUE, NEXT, FAR).contracts("NIFTY", SPOT, set()), SPOT,
                                   close_of(TUE) + 1)} == {close_of(NEXT), close_of(FAR)}


def test_a_snapshot_every_five_seconds_from_0905_to_1530_on_trading_days(tmp_path: Path) -> None:
    rec = ChainRecorder(tmp_path)
    assert not rec.claim(at(9, 4, TUE, 59))
    assert rec.claim(at(9, 5, TUE))
    assert not rec.claim(at(9, 5, TUE, 3))                    # one a slot
    assert rec.claim(at(9, 5, TUE, 4), with_quotes=True)      # the shadow bucket's quotes: recorded too
    assert rec.claim(at(9, 5, TUE, 5))
    assert rec.claim(at(15, 30, TUE)) and not rec.claim(at(15, 30, TUE, 5))
    assert not ChainRecorder(tmp_path).claim(at(10, 0, day_of(2026, 12, 25)))  # Christmas
    assert not ChainRecorder(tmp_path).claim(at(10, 0, day_of(2027, 1, 2)))   # a Saturday
    assert not ChainRecorder(None).claim(at(10, 0, TUE))                       # nowhere to keep it


def test_a_snapshot_is_one_request_with_nifty_and_becomes_one_row_per_priced_contract(tmp_path: Path) -> None:
    desk = Desk(TUE, NEXT)
    desk.now = at(9, 15, TUE, 5)
    snap = take(desk, 26_010.0, [], True, set(), lambda: desk.now)
    assert len(desk.asked) == 1 and len(desk.asked[0]) == 55  # the 52 options and three indices, in one request
    assert desk.asked[0][-3:] == ["Nifty 50", "Nifty Bank", "India VIX"]
    assert snap.spot == SPOT and len(snap.quotes) == 52  # the indices' own quotes are levels, not rows
    assert snap.levels == {"BANKNIFTY": BANK_LEVEL, "INDIAVIX": VIX_LEVEL}
    rec = ChainRecorder(tmp_path / "chain")
    assert rec.write(snap) == 52
    path = tmp_path / "chain" / "nifty-chain-2026-12-29.csv"
    text = path.read_text(encoding="utf-8")
    assert text.startswith(",".join(COLUMNS) + "\n") and text.count("time,epoch") == 1
    row = rows_of(path)[0]
    assert row == {"time": "09:15:05", "epoch": str(desk.now), "spot": "26012.35", "expiry": "2026-12-29",
                   "strike": "25700", "type": "CE", "ltp": "352.35", "bid": "352.25", "bid_qty": "650",
                   "ask": "352.45", "ask_qty": "975", "oi": "1250000", "volume": "6500000",
                   "last_trade_epoch": str(desk.now - 2), "source": "request", "banknifty": "59321.6",
                   "vix": "13.42", "bid_qty5": "3900", "ask_qty5": "4550"}
    desk.unpriced = {f"NIFTY 26000 PE {TUE}"}  # a contract the broker did not price is left out, not made up
    assert rec.write(take(desk, 26_010.0, [], True, set(), lambda: desk.now + 5)) == 51
    assert len(rows_of(path)) == 103 and path.read_text(encoding="utf-8").count("time,epoch") == 1
    desk.bank = None  # an index the broker did not price is left blank, never carried over from the last snapshot
    assert rec.write(take(desk, 26_010.0, [], True, set(), lambda: desk.now + 10)) == 51
    last = rows_of(path)[-1]
    assert (last["banknifty"], last["vix"], last["spot"]) == ("", "13.42", "26012.35")


def test_without_a_feed_price_the_broker_gives_nifty_first() -> None:
    desk = Desk(TUE, NEXT)
    snap = take(desk, None, [], True, set(), lambda: at(9, 6, TUE))
    assert len(desk.asked) == 2 and desk.asked[0] == ["Nifty 50"] and len(snap.quotes) == 52
    desk.index = None  # neither has a price: nothing to centre the strikes on
    blank = take(desk, None, [], True, set(), lambda: at(9, 6, TUE))
    assert blank.spot is None and blank.quotes == {}
    rec = ChainRecorder(Path("/nonexistent-never-written"))
    assert rec.write(blank) == 0 and rec.error is not None and "no NIFTY price" in rec.error[1]


def test_a_new_day_starts_a_new_file_and_the_phone_keeps_ten(tmp_path: Path) -> None:
    for day in range(MON - 12, MON):
        (tmp_path / file_name(day)).write_text("time\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("mine", encoding="utf-8")  # anything else in the folder is left alone
    rec = ChainRecorder(tmp_path)
    desk = Desk(TUE, NEXT)
    rec.write(take(desk, SPOT, [], True, set(), lambda: at(9, 5, MON)))
    names = sorted(p.name for p in tmp_path.iterdir())
    assert len([n for n in names if n.startswith("nifty-chain-")]) == KEEP_FILES and "notes.txt" in names
    assert names[0] == file_name(MON - 9) and file_name(MON) in names
    assert [f["day"] for f in rec.files()][:2] == ["2026-12-28", "2026-12-27"]
    assert rec.path(file_name(MON)) == tmp_path / file_name(MON)
    for bad in ("../settings.json", "notes.txt", "nifty-chain-2026-12-28.csv/x", file_name(MON - 12)):
        assert rec.path(bad) is None


def test_failures_and_waiting_are_said_plainly(tmp_path: Path) -> None:
    rec = ChainRecorder(tmp_path)
    assert rec.view(at(8, 0, TUE), None)["line"] == "Next snapshot at 09:05 today."
    assert rec.view(at(16, 0, TUE), None)["line"] == "Next snapshot at 09:05 on Wed 30 Dec."
    assert next_start(at(16, 0, day_of(2027, 1, 1))) == "09:05 on Mon 04 Jan"
    assert rec.view(at(10, 0, TUE), "Not recording on the practice feed: its prices are made up.")["status"] == "off"
    assert rec.view(at(10, 0, TUE), None)["status"] == "starting"
    rec.failed(at(10, 0, TUE), OSError("broker down"))
    view = rec.view(at(10, 0, TUE, 2), None)
    assert view["status"] == "error" and view["line"].startswith("The snapshot at 10:00:00 failed (broker down)")
    rec.write(take(Desk(TUE, NEXT), SPOT, [], True, set(), lambda: at(10, 0, TUE, 5)))
    view = rec.view(at(10, 0, TUE, 7), None)
    assert view["status"] == "recording" and view["line"] == "Recording every 5 s: last snapshot 10:00:05, 52 rows."
    assert view["today"] == {"name": "nifty-chain-2026-12-29.csv", "day": "2026-12-29",
                             "size": (tmp_path / "nifty-chain-2026-12-29.csv").stat().st_size}
    assert rec.view(at(10, 1, TUE), None)["status"] == "starting"  # nothing for a minute: not claimed as recording
    assert ChainRecorder(None).view(at(10, 0, TUE), None)["status"] == "off"


def test_after_three_failures_in_a_row_it_tries_every_30_seconds(tmp_path: Path) -> None:
    rec = ChainRecorder(tmp_path)
    for k in range(3):
        assert rec.claim(at(11, 0, TUE, 5 * k))
        rec.failed(at(11, 0, TUE, 5 * k), OSError("timed out"))
    assert "3 failed in a row: it tries every 30 s" in rec.view(at(11, 0, TUE, 11), None)["line"]
    assert not rec.claim(at(11, 0, TUE, 15)) and not rec.claim(at(11, 0, TUE, 35))
    assert rec.claim(at(11, 0, TUE, 36), with_quotes=True)  # the shadow bucket's quotes are never held back
    assert rec.claim(at(11, 0, TUE, 40))  # 30 s after the last failure
    rec.write(take(Desk(TUE, NEXT), SPOT, [], True, set(), lambda: at(11, 0, TUE, 40)))
    assert rec.fails == 0 and rec.claim(at(11, 0, TUE, 45))  # working again: every 5 s


def test_numbers_read_short_and_missing_ones_stay_empty() -> None:
    contract = Contract("k", "NIFTY", "PE", 26_000.0, close_of(TUE), 65, "x")
    snap = Snapshot(at(12, 0, TUE), 26_000.0, [contract], {"k": Quote(0.05, None, 0.1, ltt=None)})
    assert lines(snap) == [f"12:00:00,{at(12, 0, TUE)},26000,2026-12-29,26000,PE,0.05,,0,0.1,0,0,0,,request,,,,\n"]
    assert lines(snap, SOURCE_COLUMNS) == [
        f"12:00:00,{at(12, 0, TUE)},26000,2026-12-29,26000,PE,0.05,,0,0.1,0,0,0,,request\n"]
    assert lines(snap, OLD_COLUMNS) == [f"12:00:00,{at(12, 0, TUE)},26000,2026-12-29,26000,PE,0.05,,0,0.1,0,0,0,\n"]
    assert chainrec._num(112.4) == "112.4" and chainrec._num(112.45) == "112.45" and chainrec._num(None) == ""


def test_quotes_carry_the_best_bid_and_ask_quantities_and_the_best_five_levels_summed() -> None:
    upstox = {"last_price": 112.5, "oi": 10, "volume": 20, "last_trade_time": "1767000000000",
              "depth": {"buy": [{"price": 112.4, "quantity": 650, "orders": 3}, {"price": 0, "quantity": 0}],
                        "sell": [{"price": 0, "quantity": 0}, {"price": 112.6, "quantity": 975, "orders": 2}]}}
    q = _depth_quote(upstox)
    assert (q.bid, q.bid_qty, q.ask, q.ask_qty, q.ltt) == (112.4, 650.0, 112.6, 975.0, 1767000000)
    assert (q.bid_qty5, q.ask_qty5) == (650.0, 975.0)  # one priced level each side
    kite = {"last_price": 3.0, "depth": {"buy": [{"price": 0, "quantity": 0}], "sell": []}}
    q = _depth_quote(kite)
    assert (q.bid, q.bid_qty, q.ask, q.ask_qty, q.bid_qty5, q.ask_qty5) == (None, 0.0, None, 0.0, 0.0, 0.0)
    offers = [{"price": 112.6 + i / 10, "quantity": 10 * (i + 1)} for i in range(6)]
    deep = {"last_price": 112.5, "depth": {
        "buy": [{"price": 112.4 - i / 10, "quantity": 100 * (i + 1)} for i in range(6)],
        "sell": [{"price": 0, "quantity": 7}, *offers]}}
    q = _depth_quote(deep)  # six levels a side and an empty one: the best five priced levels, summed
    assert (q.bid_qty, q.bid_qty5, q.ask_qty, q.ask_qty5) == (100.0, 1500.0, 10.0, 150.0)


def runtime(desk: Desk, prices: PriceBook, now: list[int]) -> object:
    return type("Rt", (), {"error": None, "practice": False, "options": desk, "prices": prices,
                           "scanner": type("S", (), {"symbols": ["NIFTY"]})(),
                           "exchange_now": staticmethod(lambda: now[0])})()


def test_the_shadow_fills_come_from_the_recorded_snapshot(tmp_path: Path) -> None:
    controller = Controller(store=SettingsStore(tmp_path / "settings.json"))
    controller._strategy_prefs = replace(controller._strategy_prefs, enabled=True)
    controller.strategies.load(at(9, 0, EVE))
    desk = Desk(EXP, day_of(2027, 1, 12))
    desk.book = {("CE", 26000.0): (60.0, 59.5, 60.5), ("PE", 26000.0): (55.0, 54.5, 55.5),
                 ("CE", 26100.0): (25.0, 24.8, 25.2), ("PE", 25900.0): (22.0, 21.8, 22.2),
                 ("CE", 26500.0): (2.0, 1.95, 2.05), ("PE", 25500.0): (3.0, 2.95, 3.05)}
    prices = PriceBook()
    prices.on_tick(Tick("NIFTY", at(15, 19, EVE, 30), 26012.4))
    now = [at(15, 19, EVE, 5)]
    desk.now = now[0]
    controller.runtime = runtime(desk, prices, now)  # type: ignore[assignment]
    controller.hub.broadcast = lambda msg: None  # type: ignore[method-assign]
    controller.strategies_message = lambda: {"type": "strategies"}  # type: ignore[method-assign]
    assert asyncio.run(controller.option_step()) is False  # the recorder's 15:19:05 snapshot: nothing for the shadow
    assert len(desk.asked) == 1 and len(desk.asked[0]) == 55
    now[0] = desk.now = at(15, 20, EVE)
    assert asyncio.run(controller.option_step()) is True  # the condor's decision: one request serves both
    assert len(desk.asked) == 2
    asked = desk.asked[1]
    assert f"NIFTY 26500 CE {EXP}" in asked and f"NIFTY 25500 PE {EXP}" in asked  # the wings, beyond the 13 strikes
    assert len(asked) == len(set(asked)) == 55 + 2  # the band, 3 indices, the two wings; the shorts were in the band
    pos = controller.strategies.shadow_run.positions[0]
    assert pos["decision"]["k"] == 26000.0 and pos["in_at"] == at(15, 20, EVE)
    rows = rows_of(tmp_path / "chain" / file_name(EVE))
    fill = [r for r in rows if r["epoch"] == str(at(15, 20, EVE))]
    assert {(r["strike"], r["type"]) for r in fill} >= {("26500", "CE"), ("25500", "PE"), ("26100", "CE")}
    sold = next(r for r in fill if (r["strike"], r["type"]) == ("26100", "CE"))
    leg = next(leg for leg in pos["legs"] if (leg["kind"], leg["strike"]) == ("CE", 26100.0))
    assert float(sold["bid"]) == leg["in"]["t0"]["bid"] and float(sold["ltp"]) == leg["in"]["t0"]["last"]


def test_a_failed_snapshot_waits_for_the_next_slot_and_never_stops_the_app(tmp_path: Path) -> None:
    controller = Controller(store=SettingsStore(tmp_path / "settings.json"))
    controller._strategy_prefs = replace(controller._strategy_prefs, enabled=False)  # the recorder runs anyway
    desk = Desk(TUE, NEXT)
    desk.fail = True
    prices = PriceBook()
    prices.on_tick(Tick("NIFTY", at(10, 0, TUE), SPOT))
    now = [at(10, 0, TUE, 1)]
    controller.runtime = runtime(desk, prices, now)  # type: ignore[assignment]
    assert asyncio.run(controller.option_step()) is False
    assert controller.chain.error is not None and controller.chain.error[1] == "broker down"
    desk.fail = False
    now[0] += 1
    asyncio.run(controller.option_step())
    assert not (tmp_path / "chain").exists()  # not asked again within the slot
    now[0] += 3
    asyncio.run(controller.option_step())
    assert len(rows_of(tmp_path / "chain" / file_name(TUE))) == 52 and controller.chain.error is None
    view = controller._get("/api/chain", {})
    assert view["status"] == "recording" and view["files"][0]["name"] == file_name(TUE)
    controller.runtime.practice = True  # type: ignore[union-attr]
    now[0] += 5
    assert asyncio.run(controller.option_step()) is False and len(rows_of(tmp_path / "chain" / file_name(TUE))) == 52
    assert controller._get("/api/chain", {})["line"].startswith("Not recording on the practice feed")
    controller.runtime = None
    chain = controller.strategies_message()["chain"]  # the Signals tab, with no broker yet
    assert chain["status"] == "off" and chain["files"][0]["name"] == file_name(TUE)


def test_telegram_names_the_recorder_and_todays_file(tmp_path: Path) -> None:
    rec = ChainRecorder(tmp_path)
    rec.write(take(Desk(TUE, NEXT), SPOT, [], True, set(), lambda: at(10, 0, TUE)))
    now = at(10, 0, TUE, 3)
    ctx = Context(feed="upstox", news="on", covered=None, trade_value=200_000, instrument="cash", universe=180,
                  alerts=False)
    text = strategies_text({**sample_message(now, ctx), "enabled": True, "chain": rec.view(now, None)})
    kb = round((tmp_path / file_name(TUE)).stat().st_size / 1e3)
    assert ("NIFTY option-chain recorder: Recording every 5 s: last snapshot 10:00:00, 52 rows. "
            f"Today's file: {kb} KB, shared from the Trading ideas tab.") in text
    big = rec.view(now, None)
    big["today"] = {**big["today"], "size": 24_600_000}
    assert "Today's file: 24.6 MB" in strategies_text({**sample_message(now, ctx), "enabled": True, "chain": big})


# ----- read-only, and beside the alerts --------------------------------------------------------------------------
def test_the_recorder_is_off_the_alert_path_and_the_engine_has_no_order_call() -> None:
    pkg = Path(__file__).resolve().parents[1] / "obscan"
    todo, reached = list(ALERT_ROOTS), set()
    while todo:
        name = todo.pop()
        path = pkg / f"{name}.py"
        if name in reached or not path.exists():
            continue
        reached.add(name)
        todo.extend(_imports(path))
    assert "chainrec" not in reached  # the zone alerts never wait on it
    own = _imports(pkg / "chainrec.py")
    assert not own & {"news", "newsdesk", "newsprice", "newsimpact", "newstrack", "strategies", "strategydesk",
                      "shadow", "engine", "priority", "journal"}, own
    # Market data only, in the whole engine: no broker order endpoint is named anywhere (Upstox /order/..., Kite
    # /orders...), so no part of the app can place, change or cancel an order.
    order = re.compile(r"/v\d/order/|/order/(place|modify|cancel)|/orders\b|place_order|modify_order|cancel_order")
    named = sorted(p.name for p in pkg.rglob("*.py") if order.search(p.read_text(encoding="utf-8")))
    assert named == [], named
