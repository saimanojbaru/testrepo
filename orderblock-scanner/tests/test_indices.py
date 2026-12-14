"""Indices: one name for both brokers, practice indices without volume, context instead of a plan."""

from __future__ import annotations

import csv
import io
import re

import pytest

from obscan import insights as I
from obscan.config import ScannerConfig
from obscan.engine import Scanner, SymbolEngine
from obscan.feeds import kite
from obscan.feeds.simulator import SimulatedFeed
from obscan.indices import BY_SYMBOL, INDEX_SYMBOLS, canonical_index
from obscan.models import Trend
from obscan.priority import Classifier
from obscan.pulse import snapshot
from obscan.runtime import IdleFeed, Runtime
from obscan.settings import _OLD_DEFAULTS, DEFAULT_LIVE_SYMBOLS, clean_symbols, from_dict
from tests.fakes import FakeHttp
from tests.helpers import bar, ts
from tests.test_insights import zone

CFG = ScannerConfig()


# ----- names ------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("nifty", "NIFTY"), ("Nifty 50", "NIFTY"), ("NSE_INDEX|Nifty 50", "NIFTY"), ("NSE:NIFTY 50", "NIFTY"),
    ("BSE:SENSEX", "SENSEX"), ("bse sensex", "SENSEX"), ("NIFTY BANK", "BANKNIFTY"), ("banknifty", "BANKNIFTY"),
    ("BSE_INDEX|BANKEX", "BANKEX"), ("Nifty Fin Service", "FINNIFTY"), ("NIFTY MID SELECT", "MIDCPNIFTY"),
    ("midcap nifty", "MIDCPNIFTY"), ("NFO:NIFTY26DECFUT", None), ("RELIANCE", None), ("BSE", None), ("", None),
])
def test_canonical_index(text, expected):
    assert canonical_index(text) == expected


def test_settings_use_one_name_and_upgrade_untouched_defaults():
    assert clean_symbols("nifty 50, BSE:SENSEX, sbin, NFO:NIFTY26DECFUT, NSE_FO|1") == (
        "NIFTY", "SENSEX", "SBIN", "NFO:NIFTY26DECFUT", "NSE_FO|1")
    assert DEFAULT_LIVE_SYMBOLS[:len(INDEX_SYMBOLS)] == INDEX_SYMBOLS
    for old in _OLD_DEFAULTS:  # saved by an earlier release and never edited: gets the indices
        assert from_dict({"symbols": list(old)}).symbols == DEFAULT_LIVE_SYMBOLS
    assert from_dict({"symbols": ["SBIN", "INFY"]}).symbols == ("SBIN", "INFY")  # a choice is kept


def test_kite_maps_indices_to_its_own_trading_symbols():
    assert [kite.instrument_name(s) for s in INDEX_SYMBOLS] == [(BY_SYMBOL[s].kite, s) for s in INDEX_SYMBOLS]

    def dump(rows):
        out = io.StringIO()
        writer = csv.DictWriter(out, ["instrument_token", "tradingsymbol"])
        writer.writeheader()
        writer.writerows({"instrument_token": t, "tradingsymbol": s} for t, s in rows)
        return out.getvalue().encode()

    http = FakeHttp({"/instruments/NSE": dump([(256265, "NIFTY 50"), (738561, "RELIANCE")]),
                     "/instruments/BSE": dump([(265, "SENSEX"), (274441, "BANKEX")])})
    tokens = kite.resolve_tokens(http, "k", "t", ["nifty", "sensex", "BANKEX", "reliance"])
    assert tokens == {"NIFTY": 256265, "SENSEX": 265, "BANKEX": 274441, "RELIANCE": 738561}


# ----- practice feed ------------------------------------------------------------------------------
def test_practice_indices_are_their_fitted_baskets_without_volume():
    from obscan.drivers import basket, member_symbols

    feed = SimulatedFeed.market(seed=5, warmup_days=0)
    assert feed.symbols[:len(INDEX_SYMBOLS)] == list(INDEX_SYMBOLS)
    assert set(feed._baskets) == set(INDEX_SYMBOLS) and not feed._members
    assert set(feed.extras) == member_symbols() - set(feed.symbols)  # priced, but no tiles
    nifty = basket("NIFTY")
    top = nifty.members[0]
    assert feed._base_px[top.symbol] == pytest.approx(nifty.price_at_fit(top), rel=2e-3)  # the real price
    bars = feed.bars(2)
    by = {}
    for b in bars:
        by.setdefault(b.symbol, []).append(b)
    for sym in INDEX_SYMBOLS:
        assert by[sym] and sum(b.volume for b in by[sym]) == 0
    # NIFTY = fitted level + each member's points per rupee times its price change: check the last bar.
    last_start = by["NIFTY"][-1].start
    moved = sum(m.k * (next(b.close for b in reversed(by[m.symbol]) if b.start <= last_start)
                       - feed._base_px[m.symbol]) for m in nifty.members)
    assert by["NIFTY"][-1].close == pytest.approx(nifty.level + moved, rel=1e-3)
    lone = SimulatedFeed(symbols=["SENSEX"], seed=1).bars(1)  # no members: its own walk, still no volume
    assert lone and {b.symbol for b in lone} == {"SENSEX"} and sum(b.volume for b in lone) == 0
    legacy = SimulatedFeed(symbols=["NIFTY", "NOTAMEMBER"], seed=2)  # no basket member: equal-weighted fallback
    assert legacy._members == {"NIFTY": ("NOTAMEMBER",)} and not legacy._baskets


# ----- context instead of a plan -----------------------------------------------------------------
def index_engine(price, trend=Trend.UP):
    eng = SymbolEngine("NIFTY", CFG)
    eng.session.on_bar(bar(ts(0, 9, 15), 100, 101, 99.5, 100.2, 0, symbol="NIFTY"))
    eng.last_price, eng.last_ts = price, ts(0, 13, 30)
    eng.trend = lambda tf: trend
    return eng


def test_overlapping_demand_and_supply_read_as_one_contested_band():
    eng = index_engine(100.5)
    eng.zones.add(zone(top=100.9, bottom=100.2, zid="D1"))                      # demand around price
    eng.zones.add(zone(I.Direction.BEAR, top=101.0, bottom=100.4, zid="S1"))   # supply overlapping it
    s = I.build_setup(eng)
    assert (s.support.id, s.resistance.id) == ("D1", "S1")
    assert "overlap at 100.20–101.00: a contested area, not a level" in s.action
    assert "Support 100.20" not in s.action and "Resistance 100.40" not in s.action


def test_index_gets_levels_not_a_trade_plan():
    eng = index_engine(100.5)
    eng.zones.add(zone(top=100.8, bottom=100.3, zid="D1"))                      # demand, price inside
    eng.zones.add(zone(top=99.0, bottom=98.0, zid="D2"))                        # deeper demand
    eng.zones.add(zone(I.Direction.BEAR, top=102.5, bottom=102.0, zid="S1"))   # supply above
    s = I.build_setup(eng)
    assert s.state == "index" and s.grade == "-" and s.checks == ()
    assert s.entry is None and s.stop is None and s.targets == () and s.rr is None and s.vwap is None
    assert (s.support.id, s.resistance.id) == ("D1", "S1")
    assert s.action.startswith("Up: ") and "Support 100.30–100.80" in s.action and "price is inside" in s.action
    assert "Resistance 102.00–102.50" in s.action and "CE" not in s.action
    bare = I.build_setup(index_engine(100.5, Trend.NONE))
    assert bare.action.startswith("Mixed") and bare.support is None and "Support" not in bare.action


def test_snapshot_keeps_indices_out_of_breadth_ranks_and_picks():
    feed = SimulatedFeed(symbols=["BANKNIFTY", "NIFTY", "HDFCBANK", "SBIN", "INFY"], seed=4, warmup_days=0)
    scanner = Scanner(feed.symbols, CFG)
    for b in feed.bars(3):
        scanner.handle(b)
    setups = {s: I.build_setup(e) for s, e in scanner.engines.items()}
    snap = snapshot(scanner, setups, with_paths=True)
    assert [t["symbol"] for t in snap["indices"]] == ["NIFTY", "BANKNIFTY"]  # table order, not feed order
    assert {t["symbol"] for t in snap["tiles"]} == {"HDFCBANK", "SBIN", "INFY"}
    assert snap["breadth"]["n"] == 3 and not set(snap["picks"]) & set(INDEX_SYMBOLS)
    assert all(s["name"] != "INDEX" for s in snap["sectors"])
    nifty = snap["indices"][0]
    assert nifty["full_name"] == "Nifty 50" and nifty["vwap"] is None and "rank" not in nifty
    assert nifty["setup"]["state"] == "index" and "worse than random ones" in nifty["setup"]["note"]
    words = f"{nifty['setup']['note']} {nifty['setup']['action']}".lower()
    assert not {"entry", "entries", "stop", "target"} & set(re.findall(r"[a-z]+", words))  # F-76
    assert set(snap["paths"]) == set(feed.symbols)


def test_index_zone_alerts_never_buzz_and_carry_no_plan():
    tag = Classifier().tag
    zone_alert = {"kind": "zone_touched", "symbol": "NIFTY", "score": 99, "plan": "x", "grade": "A"}
    assert tag(zone_alert)["tier"] == "low"
    stock = {**zone_alert, "symbol": "SBIN", "ts": 1000,
             "costs": {"rows": {"options": {"cost_r": 0.05, "net_r": 0.096}}}}
    assert tag(stock)["tier"] == "critical"
    # A PDH/PDL break is still news, but tested it is not a signal (the index followed by 1-2 bp, not significant)
    assert tag({"kind": "breakout", "symbol": "NIFTY"})["tier"] == "medium"
    feed = SimulatedFeed(symbols=["NIFTY", "SBIN"], seed=3, warmup_days=0)
    rt = Runtime(IdleFeed(["NIFTY", "SBIN"]), CFG, 0)
    for b in feed.bars(4):
        rt.process(b)
    touches = [a for a in rt.alerts if a["kind"] == "zone_touched" and a["symbol"] == "NIFTY"]
    assert touches and not any("plan" in a for a in touches)


def test_picks_command_leads_with_the_indices():
    from tests.test_telegram import make_bot, message

    feed = SimulatedFeed(symbols=["NIFTY", "SENSEX", "SBIN", "INFY"], seed=3, warmup_days=0)
    rt = Runtime(IdleFeed(feed.symbols), CFG, 60)
    for b in feed.bars(2):
        rt.process(b)
    bot, _ = make_bot(rt)
    lines = bot.handle_update(message("/picks")).splitlines()
    assert lines[0].startswith("NIFTY ") and " · SENSEX " in lines[0] and "%" in lines[0]
    assert lines[1] == "Breadth " + lines[1].split(" ", 1)[1] and "of 2" in lines[1]
