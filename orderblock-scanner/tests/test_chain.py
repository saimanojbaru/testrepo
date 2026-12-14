"""The Flow tab's option layer: open interest and its change, walls, max pain, the straddle and the
expiry-day pin around the price, for an index or a stock. Levels, never a plan (F-76, F-79)."""

from __future__ import annotations

import asyncio
import re

import pytest

from obscan import chain
from obscan.chain import (
    INDEX_NOTE,
    NOTE,
    OiBaseline,
    chain_text,
    chain_view,
    expiry_strip,
    max_pain,
    straddle,
    walls,
)
from obscan.evidence import CHAIN_TESTS
from obscan.net import BrokerError
from obscan.options import Contract, OptionDesk, Quote, sim_contracts, sim_oi
from tests.helpers import ts

PLAN_WORDS = re.compile(r"\b(entry|entries|stop|stops|target|targets|buy|sell)\b", re.IGNORECASE)
FRIDAY, TUESDAY = 1, 5  # 2026-01-02 and 2026-01-06, NIFTY's weekly expiry
EXPIRY = ts(TUESDAY, 15, 30)


def contract(strike: float, kind: str, expiry: int = EXPIRY, underlying: str = "NIFTY") -> Contract:
    label = f"{underlying} {strike:g} {kind}"
    return Contract(f"K{strike:g}{kind}{expiry}", underlying, kind, strike, expiry, 65, label)


def quote(oi: float, mid: float = 10.0) -> Quote:
    return Quote(mid, mid - 0.05, mid + 0.05, oi)


# ----- open interest baseline ------------------------------------------------------------------------
def test_oi_change_counts_from_the_first_read_today_and_restarts_each_day():
    base, first = OiBaseline(), ts(FRIDAY, 9, 20)
    assert base.change("A", 1000.0, first) == (0.0, first)
    assert base.change("A", 1600.0, first + 600) == (600.0, first)
    assert base.change("A", 900.0, first + 1200) == (-100.0, first)
    tomorrow = ts(FRIDAY + 1, 9, 20)
    assert base.change("A", 5000.0, tomorrow) == (0.0, tomorrow)


def test_oi_baseline_drops_old_days_once_full(monkeypatch):
    monkeypatch.setattr(chain, "MAX_TRACKED", 3)
    base, day1, day2 = OiBaseline(), ts(FRIDAY, 10, 0), ts(FRIDAY + 1, 10, 0)
    for key in ("A", "B", "C"):
        base.change(key, 100.0, day1)
    base.change("D", 100.0, day2)  # full: yesterday's three go
    base.change("E", 100.0, day2)
    assert set(base._first) == {"D", "E"}


# ----- the strip, walls, max pain, straddle ---------------------------------------------------------
def test_expiry_strip_reads_the_nearest_live_expiry_around_the_money():
    later = EXPIRY + 7 * 86400
    gone = ts(FRIDAY - 1, 15, 30)
    contracts = [contract(k, kind, e) for e in (gone, EXPIRY, later) for k in range(25000, 27001, 100)
                 for kind in ("CE", "PE")]
    read, strikes, atm = expiry_strip(contracts, 26040.0, ts(FRIDAY, 10, 0), width=3)
    assert atm == 26000 and strikes == [25700, 25800, 25900, 26000, 26100, 26200, 26300]
    assert len(read) == 14 and {c.expiry for c in read} == {EXPIRY}
    edge = expiry_strip(contracts, 25010.0, ts(FRIDAY, 10, 0), width=3)
    assert edge[1] == [25000, 25100, 25200, 25300] and edge[2] == 25000  # the strip's end: fewer below
    assert expiry_strip(contracts, 0.0, ts(FRIDAY, 10, 0)) == ([], [], None)
    assert expiry_strip(contracts, 26000.0, later + 1) == ([], [], None)


def test_walls_are_the_heaviest_call_above_and_put_below_the_price():
    oi = {(25900, "CE"): 9e6, (26000, "CE"): 1e6, (26100, "CE"): 3e6, (26200, "CE"): 2e6,
          (25800, "PE"): 2e6, (25900, "PE"): 4e6, (26000, "PE"): 1e6, (26100, "PE"): 9e6}
    read = [contract(k, kind) for k, kind in oi]
    quotes = {c.key: quote(oi[(c.strike, c.kind)]) for c in read}
    w = walls(read, quotes, 26040.0)  # the 25,900 call and the 26,100 put are on the wrong side: ignored
    assert w == {"call": 26100, "call_oi": 3e6, "put": 25900, "put_oi": 4e6}
    assert walls(read, {}, 26040.0) == {"call": None, "call_oi": None, "put": None, "put_oi": None}


def test_max_pain_is_where_holders_would_collect_least():
    read = [contract(90, "CE"), contract(110, "PE"), contract(100, "CE")]
    quotes = {read[0].key: quote(100), read[1].key: quote(1000), read[2].key: quote(0)}
    # settle 90 pays the puts 20 x 1,000; 100 pays 10 x 100 + 10 x 1,000; 110 pays the calls 20 x 100 only
    assert max_pain(read, quotes) == 110
    assert max_pain(read, {}) is None


def test_straddle_is_the_money_strikes_call_plus_put():
    read = [contract(26000, "CE"), contract(26000, "PE"), contract(26100, "CE")]
    quotes = {read[0].key: quote(0, 120.0), read[1].key: quote(0, 110.0), read[2].key: quote(0, 70.0)}
    assert straddle(read, quotes, 26000, 26000.0) == {"strike": 26000, "price": 230.0, "move_pct": 0.88}
    assert straddle(read[:1], quotes, 26000, 26000.0) is None


# ----- the whole view, on the practice desk -----------------------------------------------------------
def desk_at(when: int) -> OptionDesk:
    return OptionDesk("sim", clock=lambda: when)


def test_index_chain_shows_two_strikes_either_side_with_levels_and_no_plan():
    view = chain_view(desk_at(ts(FRIDAY, 10, 0)), "NIFTY", 26010.0, {"NIFTY"}, OiBaseline())
    strikes = sorted({r["strike"] for r in view["rows"]})
    assert view["atm"] == 26000 and strikes == [25800, 25900, 26000, 26100, 26200] and len(view["rows"]) == 10
    assert view["index"] and view["practice"] and view["note"] == f"{INDEX_NOTE} {NOTE}"
    assert not view["expiry_today"] and view["pin"] is None and view["expiry"] == "06 Jan"
    assert view["walls"]["call"] >= 26010 >= view["walls"]["put"] and view["max_pain"] is not None
    assert view["straddle"]["strike"] == 26000 and view["straddle"]["move_pct"] > 0
    for r in view["rows"]:
        assert r["iv"] == pytest.approx(18.0, abs=1.0) and r["gamma_1pct"] > 0 and r["liquidity"] == "ok"
        wall = view["walls"]["call" if r["kind"] == "CE" else "put"]
        assert ("wall" in r["flags"]) == (r["strike"] == wall)
    assert not PLAN_WORDS.search(view["note"])


def test_the_note_says_what_the_two_year_test_found():
    nifty = CHAIN_TESTS["NIFTY"]
    assert "Tested on two years" in NOTE and f"{nifty['straddle'][0]:.2f} of its price" in NOTE
    assert f"{nifty['call_wall'][0]:.0%}" in NOTE and "never tested" not in NOTE and not PLAN_WORDS.search(NOTE)


def test_stock_chain_has_the_plain_note_and_its_own_strikes():
    view = chain_view(desk_at(ts(FRIDAY, 10, 0)), "SBIN", 801.0, {"SBIN"}, OiBaseline())
    assert not view["index"] and view["note"] == NOTE and view["atm"] == 800 and view["expiry"] == "27 Jan"
    assert sorted({r["strike"] for r in view["rows"]}) == [796, 798, 800, 802, 804]


def test_expiry_day_marks_the_pin_strike():
    view = chain_view(desk_at(ts(TUESDAY, 11, 0)), "NIFTY", 26010.0, {"NIFTY"}, OiBaseline())
    assert view["expiry_today"] and view["pin"] is not None
    assert abs(view["pin"]["strike"] - view["atm"]) <= 300  # within PIN_STRIKES of the money
    pinned = [r for r in view["rows"] if "pin" in r["flags"]]
    assert all(r["strike"] == view["pin"]["strike"] for r in pinned) and len(pinned) == 2
    assert "EXPIRY TODAY" in chain_text(view) and "Expiry-day pin" in chain_text(view)


def test_oi_change_shows_from_the_second_read():
    base, first = OiBaseline(), ts(FRIDAY, 10, 0)
    one = chain_view(desk_at(first), "NIFTY", 26010.0, {"NIFTY"}, base)
    assert all(r["oi_chg"] == 0 and r["oi_since"] == first for r in one["rows"])
    text = chain_text(one)
    assert "OI change shows from the next read" in text and "(+" not in text
    two = chain_view(desk_at(first + 900), "NIFTY", 26110.0, {"NIFTY"}, base)  # the price moved a strike
    seen = {r["key"] for r in one["rows"]}
    for r in two["rows"]:
        if r["key"] in seen:
            assert r["oi_since"] == first and r["oi_chg"] == r["oi"] - next(
                o["oi"] for o in one["rows"] if o["key"] == r["key"])
        else:
            assert r["oi_since"] == first + 900 and r["oi_chg"] == 0  # a strike read for the first time
    text = chain_text(two)
    assert "OI change since 10:00, this app's first read today." in text and re.search(r"\([+-]\d", text)


def test_chain_text_is_levels_without_plan_words():
    view = chain_view(desk_at(ts(FRIDAY, 10, 0)), "NIFTY", 26010.0, {"NIFTY"}, OiBaseline())
    text = chain_text(view)
    lines = text.splitlines()
    assert lines[0].startswith("[Practice] NIFTY options, expiry 06 Jan") and lines[1] == "Levels, not a plan."
    assert lines[2].startswith("Call wall ") and "max pain" in lines[2] and "(over the 13 strikes read)" in lines[2]
    assert lines[3].startswith("Straddle 26,000: ") and "not a forecast" in lines[3]
    table = [line for line in lines if re.match(r"[ *]\d", line)]
    assert len(table) == 5 and table[2].startswith("*26,000: ")
    assert not PLAN_WORDS.search(text)


def test_chain_view_says_when_the_broker_has_nothing():
    class Empty:
        broker = "upstox"

        def __init__(self, contracts, quotes):
            self._contracts, self._quotes = contracts, quotes

        def clock(self):
            return ts(FRIDAY, 10, 0)

        def contracts(self, underlying, spot, watched):
            return self._contracts

        def quotes(self, contracts, spot):
            return self._quotes

    with pytest.raises(BrokerError, match="no options found for NIFTY"):
        chain_view(Empty([], {}), "NIFTY", 26000.0, {"NIFTY"}, OiBaseline())
    with pytest.raises(BrokerError, match="no quotes for NIFTY options"):
        chain_view(Empty([contract(26000, "CE")], {}), "NIFTY", 26000.0, {"NIFTY"}, OiBaseline())


def test_practice_open_interest_peaks_near_the_money_and_is_whole_lots():
    contracts = {(c.strike, c.kind): c for c in sim_contracts("NIFTY", 26010.0, ts(FRIDAY, 10, 0))}
    oi = {k: sim_oi(c, 26010.0) for k, c in contracts.items()}
    assert oi[(26100, "CE")] > oi[(26500, "CE")] > 0  # fades away from the money
    assert oi[(26100, "CE")] > oi[(25900, "CE")]       # out of the money is where writers sell
    assert oi[(26400, "CE")] > oi[(26300, "CE")]       # round strikes are heavier
    assert all(v % 65 == 0 for v in oi.values())


# ----- the route and the Telegram commands ---------------------------------------------------------
def flow_runtime():
    from obscan.config import ScannerConfig
    from obscan.feeds.simulator import SimulatedFeed
    from obscan.live import index_extras
    from obscan.runtime import IdleFeed, Runtime

    priced = ["NIFTY", "SBIN", "INFY", "HDFCBANK"]
    feed = SimulatedFeed(symbols=priced, extras=index_extras(priced), seed=3, warmup_days=0)
    rt = Runtime(IdleFeed([*priced, "NEWCO"]), ScannerConfig(), 60)  # watched, never priced
    for b in feed.bars(4):
        rt.process(b)
    rt.options = OptionDesk("sim", clock=lambda: rt.scanner.engines["NIFTY"].last_ts)
    return rt


@pytest.fixture(scope="module")
def rt():
    return flow_runtime()


def test_flow_routes(rt):
    from obscan.controller import ApiError, Controller

    controller = Controller()
    controller.runtime = rt

    async def body():
        flow = await controller.dispatch("GET", "/api/flow")
        nifty = await controller.dispatch("GET", "/api/flow/chain/NIFTY")
        sbin = await controller.dispatch("GET", "/api/flow/chain/SBIN")
        codes = {}
        for symbol in ("NOPE", "NEWCO"):
            with pytest.raises(ApiError) as info:
                await controller.dispatch("GET", f"/api/flow/chain/{symbol}")
            codes[symbol] = info.value.status
        desk, rt.options = rt.options, None
        try:
            with pytest.raises(ApiError) as info:
                await controller.dispatch("GET", "/api/flow/chain/NIFTY")
            codes["starting"] = info.value.status
        finally:
            rt.options = desk
        return flow, nifty, sbin, codes

    flow, nifty, sbin, codes = asyncio.run(body())
    assert flow["type"] == "flow" and "NIFTY" in flow["indices"] and {r["symbol"] for r in flow["stocks"]} >= {"SBIN"}
    assert nifty["index"] and len(nifty["rows"]) == 10 and not sbin["index"]
    assert codes == {"NOPE": 404, "NEWCO": 409, "starting": 503}


def test_telegram_flow_and_chain(rt):
    from obscan.telegram import ChainRequest, TelegramBot, TelegramClient
    from tests.fakes import FakeHttp
    from tests.test_telegram import TOKEN, message

    bot = TelegramBot(TelegramClient(TOKEN, FakeHttp()), "4242", lambda: rt)
    flow = bot.handle_update(message("/flow"))
    assert flow.startswith("NIFTY") and "not a tested signal" in flow and "est." in flow
    assert "Tested, and no edge" in flow
    assert "Top 5" in flow or "top 5" in flow
    assert bot.handle_update(message("/flow nope")).startswith("Usage: /flow [")
    request = bot.handle_update(message("/chain"))
    assert isinstance(request, ChainRequest)
    text = asyncio.run(request.answer())
    assert text.startswith("[Practice] NIFTY options") and not PLAN_WORDS.search(text)
    assert isinstance(bot.handle_update(message("/chain sbin")), ChainRequest)
    assert bot.handle_update(message("/chain nope")) == "NOPE is not on the watchlist. Usage: /chain [INDEX|SYMBOL]"
    assert bot.handle_update(message("/chain newco")) == "No price for NEWCO yet."
