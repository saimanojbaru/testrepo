import asyncio
from types import SimpleNamespace

from obscan.config import ScannerConfig
from obscan.journal import Journal
from obscan.options import OptionDesk, expiry_ts
from obscan.optwatch import FRESH_SEC, OptionWatch
from obscan.priority import NotifyPrefs, Router
from obscan.runtime import IdleFeed, Runtime
from obscan.sectors import is_index
from tests.helpers import bar, ts

NOW = expiry_ts("2026-12-14") - 6 * 3600  # 09:30 IST on a Monday
ITEM = {"symbol": "RELIANCE", "direction": "bull", "spot": 1460.0, "entry": 1460.0, "stop": 1455.0,
        "target": 1470.0, "grade": "A", "source": "the card's plan"}


def setup(state, dist, entry=100.0, stop=99.0):
    return SimpleNamespace(state=state, distance_pct=dist, entry=entry, stop=stop)


def sim_watch(clock):
    return OptionWatch(OptionDesk("sim", clock=lambda: clock["now"]), clock=lambda: clock["now"])


def test_candidates_are_stock_plans_in_or_near_their_zone_nearest_first():
    setups = {"SBIN": setup("approaching", 0.3), "INFY": setup("in_zone", 0.0), "NIFTY": setup("in_zone", 0.0),
              "TCS": setup("extended", 0.1), "LT": setup("approaching", 0.2, entry=None)}
    assert OptionWatch.candidates(setups, is_index) == ["INFY", "SBIN"]


def test_price_many_caches_the_contract_an_alert_would_carry():
    clock = {"now": NOW}
    watch = sim_watch(clock)
    watch.price_many([ITEM, {**ITEM, "symbol": "BROKEN", "spot": -1.0}], {"RELIANCE"})
    row = watch.cached("RELIANCE", "bull")
    assert row["moneyness"] == "ATM" and row["practice"] and row["cost_r"] > 0 and row["vol_point_r"] > 0
    assert row["liquidity"] == "ok" and row["expiry"] == "29 Dec"  # stock options: the monthly expiry
    assert watch.cached("RELIANCE", "bear") is None and "BROKEN" in watch.errors and watch.practice
    q = watch.quote(row, "RELIANCE", 1462.0)
    assert q["bid"] < q["ask"] and q["at"] == int(NOW)
    clock["now"] += FRESH_SEC + 1
    assert watch.cached("RELIANCE", "bull") is None  # too old to put on an alert


def test_runtime_follows_the_alerts_option_to_its_outcome(tmp_path):
    clock = {"now": NOW}
    journal = Journal(tmp_path)
    rt = Runtime(IdleFeed(["RELIANCE"]), ScannerConfig(), 0, journal=journal)
    rt.option_watch = sim_watch(clock)
    rt.option_watch.price_many([ITEM], {"RELIANCE"})
    option = rt.option_watch.cached("RELIANCE", "bull")
    alert = {"ts": int(NOW), "symbol": "RELIANCE", "grade": "A", "tier": "high", "plan": "p", "entry": 1460.0,
             "stop": 1455.0, "direction": "bull", "option": option}
    asyncio.run(rt._option_entry(alert))
    clock["now"] += 600
    outcome = {"exit_ts": int(clock["now"]), "r": 2.0, "outcome": "win", "symbol": "RELIANCE", "alert_ts": int(NOW)}
    asyncio.run(rt._option_exit(alert, outcome, 1470.0))
    entry = journal.rows("option_entry")[0]
    result = journal.rows("option_outcome")[0]
    assert entry["key"] == option["key"] and entry["ask"] > entry["bid"] and entry["practice"]
    assert result["r"] is not None and result["r"] > 0 and result["stock_r"] == 2.0 and result["practice"]


def test_expiry_day_stock_option_is_sold_by_1525_never_held_to_settlement(tmp_path):
    """F-80: a stock option in the money at 15:30 on its expiry day settles by delivery of the shares. The
    forward test never holds one that long: the plan closes at 15:25 at the latest and its option leg is
    sold at the bid read then, even when the stock sends no bar in its last minutes."""
    from obscan.models import BarClosed

    close = expiry_ts("2026-12-29")  # RELIANCE's monthly expiry, 15:30 IST
    clock = {"now": close - 3600}    # 14:30
    journal = Journal(tmp_path)
    rt = Runtime(IdleFeed(["RELIANCE", "SBIN"]), ScannerConfig(), 0, journal=journal)
    rt.option_watch = sim_watch(clock)
    rt.option_watch.price_many([ITEM], {"RELIANCE"})
    option = rt.option_watch.cached("RELIANCE", "bull")
    assert option["expiry_today"] and option["expiry"] == "29 Dec"
    alert = {"ts": int(clock["now"]), "symbol": "RELIANCE", "grade": "A", "tier": "high", "plan": "p",
             "entry": 1460.0, "stop": 1455.0, "direction": "bull", "option": option}

    async def session():
        rt.tracker.watch(alert)
        rt._option_alerts[("RELIANCE", alert["ts"])] = alert
        await rt._option_entry(alert)
        for minute in range(1, 60):  # 14:31 to 15:29; RELIANCE goes quiet after 15:10
            start = close - 3600 + minute * 60
            clock["now"] = start + 60
            symbols = ("RELIANCE", "SBIN") if start < close - 20 * 60 else ("SBIN",)
            for symbol in symbols:
                rt.scanner.handle(bar(start, 1461, 1462, 1459, 1461, symbol=symbol))
                rt._route(BarClosed(bar(start, 1461, 1462, 1459, 1461, symbol=symbol)))
            await asyncio.sleep(0)
            while rt._tasks:
                await asyncio.gather(*list(rt._tasks))

    asyncio.run(session())
    outcome = journal.rows("outcome")[0]
    result = journal.rows("option_outcome")[0]
    assert outcome["outcome"] == "timeout" and outcome["exit_ts"] == close - 5 * 60  # 15:25, by the clock
    assert result["exit_ts"] <= close - 5 * 60 and result["exit_bid"] is not None and result["r"] is not None
    assert rt.tracker.pending() == 0 and not rt._option_alerts


def test_runtime_pushes_the_digest_to_its_channel_only():
    seen = []
    phone = Router(NotifyPrefs("low", digest_min=15))
    rt = Runtime(IdleFeed(["SBIN"]), ScannerConfig(), 0, sinks=[seen.append],
                 routers={"phone": phone, "telegram": Router(NotifyPrefs("low"))})
    phone.held.append({"kind": "sweep", "symbol": "SBIN", "tier": "high", "ts": 1, "time": "10:00", "text": "t"})
    phone._last_digest = rt.exchange_now() - 16 * 60
    sent = rt.push_digests()
    assert len(sent) == 1 and sent[0]["route"] == {"phone": {"send": True, "reason": "scheduled digest"}}
    assert sent[0]["title"].startswith("Digest: 1") and "SBIN" in sent[0]["text"] and seen == sent
    assert rt.push_digests() == []  # nothing left to send


def test_runtime_notes_minutes_a_stock_skipped():
    rt = Runtime(IdleFeed(["SBIN", "NIFTY"]), ScannerConfig(), 0)
    for t in (ts(0, 10, 0), ts(0, 10, 1), ts(0, 10, 6), ts(1, 9, 15)):
        rt._check_gap(bar(t, 1, 1, 1, 1, symbol="SBIN"))
    rt._check_gap(bar(ts(0, 10, 0), 1, 1, 1, 1, symbol="NIFTY"))
    rt._check_gap(bar(ts(0, 10, 30), 1, 1, 1, 1, symbol="NIFTY"))  # indices are not checked
    assert [(g["symbol"], g["minutes"]) for g in rt.gaps] == [("SBIN", 4)]
    assert rt.health()["gaps"][0]["from"] == ts(0, 10, 2)
