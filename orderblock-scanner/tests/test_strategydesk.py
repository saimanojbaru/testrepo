"""The Signals tab around the strategy engine: saving the paper trades, the alerts, the tab's data, Telegram, the
settings, the controller's wiring, and the guard that keeps it all beside the zone alerts, never on their path."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest

from obscan import strategydesk
from obscan.calendar import parse_events
from obscan.config import ScannerConfig
from obscan.controller import Controller, strategy_universe
from obscan.costs import charges
from obscan.drivers import PriceBook
from obscan.feeds.base import Tick
from obscan.news import FILING, HEADLINE, NewsItem
from obscan.settings import Settings, StrategySettings, apply_update, from_dict, public_view
from obscan.stocknames import FNO_NAMES
from obscan.strategies import CLOSED, DROPPED, MISSED, OPEN, REGISTERED, REGISTERED_FROM, CloseRefs
from obscan.strategydesk import Context, StrategyDesk, news_view, paper_cost_bps, strategies_text
from obscan.telegram import TelegramBot, format_alert
from tests.test_controller import sim_factory
from tests.test_flow import _imports
from tests.test_news import ALERT_ROOTS
from tests.test_strategies import DAY, NIGHT, FakeQuotes, at, full_record

CTX = Context(feed="upstox", news="on", covered=(NIGHT - 60, at(9, 10)), trade_value=500_000.0,
              instrument="cash", universe=96, alerts=True)


def desk(folder: Path | None) -> StrategyDesk:
    return StrategyDesk(folder, lambda price: 10.0, weights={"ZZZ": 1.0}, min_market=1)


def gap_day(d: StrategyDesk) -> tuple[FakeQuotes, list]:
    """The engine test's gap fade, through the desk: AAA gaps down 3.5% with NIFTY, no filing."""
    q = FakeQuotes({"AAA": 100.0, "NIFTY": 20000.0}, indicative={"AAA": 96.5, "NIFTY": 19840.0})
    events = d.step(at(9, 2), q, full_record())
    return q, events


# ----- the record ------------------------------------------------------------------------------------------------
def test_a_finished_paper_trade_is_saved_once_and_the_day_survives_a_restart(tmp_path) -> None:
    d = desk(tmp_path)
    d.load(at(8, 50))
    q, events = gap_day(d)
    assert [k for k, _ in events] == ["new"]
    today = json.loads((tmp_path / "today.json").read_text())
    assert today["day"] == DAY and today["signals"][0]["symbol"] == "AAA"

    q.ind, q.open = {}, {"AAA": 96.0, "NIFTY": 19800.0}
    assert [k for k, _ in d.step(at(9, 9), q, full_record())] == ["entered"]
    restarted = desk(tmp_path)  # a Settings save rebuilds the runtime, not the desk; a phone restart does
    restarted.load(at(10, 0))
    sig = restarted.book.signals[("gap_fade", "AAA")]
    assert (sig.state, sig.entry, restarted.book.locked) == (OPEN, 96.0, True)
    q.path = {"AAA": lambda ts: 97.0}
    (kind, closed), = restarted.step(at(15, 30), q, full_record())
    assert kind == "closed" and closed.state == CLOSED
    lines = (tmp_path / "trades.jsonl").read_text().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["net_bps"] == 94.2
    restarted._finish(closed)  # the same trade again: never counted twice
    assert len((tmp_path / "trades.jsonl").read_text().splitlines()) == 1

    later = desk(tmp_path)
    later.load(at(9, 0, day=DAY + 1))  # another day: yesterday's rows stay behind, its trade stays in the tally
    assert later.book.signals == {} and len(later.records) == 1
    (tmp_path / "today.json").write_text("{broken")
    desk(tmp_path).load(at(10, 0))  # a damaged day file starts the day afresh


def test_a_missed_exit_is_saved_and_damaged_lines_are_skipped(tmp_path) -> None:
    d = desk(tmp_path)
    q, _ = gap_day(d)
    q.ind, q.open = {}, {"AAA": 96.0, "NIFTY": 19800.0}
    d.step(at(9, 9), q, full_record())
    events = d.step(at(9, 0, day=DAY + 1), FakeQuotes({}), full_record())  # no price at the exit, then a new day
    assert [k for k, _ in events] == ["missed"]
    with open(tmp_path / "trades.jsonl", "a", encoding="utf-8") as fh:
        fh.write("not json\n" + json.dumps({"rule": "unknown", "day": 1}) + "\n")
    again = desk(tmp_path)
    again.load(at(9, 0, day=DAY + 1))
    assert [r["state"] for r in again.records] == [MISSED]


def test_a_day_saved_by_0_18_restores_without_its_order_fade_and_old_trades_count_as_before(tmp_path) -> None:
    """0.18 saved "orders_done" and order-fade rows, and its trades carry no settings fingerprint."""
    d = desk(tmp_path)
    q, _ = gap_day(d)
    saved = json.loads((tmp_path / "today.json").read_text())
    (row,) = saved["signals"]
    old_row = {k: v for k, v in row.items() if k != "fingerprint"}
    order = {**old_row, "rule": "order_fade", "symbol": "GRSE", "side": -1}
    (tmp_path / "today.json").write_text(json.dumps({**saved, "orders_done": True, "signals": [old_row, order]}))
    old_trades = [{"rule": "gap_fade", "symbol": "OLD", "day": DAY - 1, "side": -1, "net_bps": 25.0, "checked": True,
                   "early": True, "state": "closed"},
                  {"rule": "order_fade", "symbol": "GRSE", "day": DAY - 1, "side": -1, "net_bps": 60.0,
                   "checked": True, "early": True, "state": "closed"}]
    (tmp_path / "trades.jsonl").write_text("".join(json.dumps(r) + "\n" for r in old_trades))
    again = desk(tmp_path)
    again.load(at(9, 3))
    assert list(again.book.signals) == [("gap_fade", "AAA")]
    assert again.book.signals[("gap_fade", "AAA")].fingerprint == ""  # 0.18 kept none
    assert [r["symbol"] for r in again.records] == ["OLD"]  # the order fade's trade is no longer read
    (tally,) = [t for t in again.message(at(9, 3), q, CTX)["tally"] if t["rule"] == "gap_fade"]
    assert (tally["n"], tally["before"]["n"]) == (0, 1)
    (hist,) = again.message(at(9, 3), q, CTX)["history"]
    assert hist["standing"] == "before" and "before the registered test" in hist["standing_word"]


def test_a_trade_under_the_registered_settings_is_counted_and_others_are_listed_apart(tmp_path) -> None:
    registered = StrategyDesk(tmp_path, lambda price: 17.0, weights={"ZZZ": 1.0})  # 20 stocks for a market
    prev = {f"S{n}": 100.0 for n in range(20)} | {"NIFTY": 20000.0}
    opening = {s: 99.0 for s in prev if s != "NIFTY"} | {"S0": 96.0, "NIFTY": 19800.0}  # the market -1%
    q = FakeQuotes(prev, opening=opening, path={"S0": lambda ts: 97.0})
    day = REGISTERED_FROM
    (kind, sig), = registered.step(at(9, 9, day=day), q, full_record_on(day))
    assert (kind, sig.symbol, sig.fingerprint) == ("late", "S0", REGISTERED["gap_fade"])
    registered.step(at(15, 30, day=day), q, full_record_on(day))
    msg = registered.message(at(15, 31, day=day), q, CTX)
    (gap,) = [t for t in msg["tally"] if t["rule"] == "gap_fade"]
    assert (gap["n"], gap["changed"]["n"], gap["before"]["n"]) == (1, 0, 0)
    assert msg["history"][0]["standing"] == "counted"
    changed = StrategyDesk(None, lambda price: 17.0, weights={"ZZZ": 1.0}, min_market=1)
    (_, other), = changed.step(at(9, 9, day=day), q, full_record_on(day))
    assert other.fingerprint != REGISTERED["gap_fade"]
    row = changed.message(at(11, 0, day=day), q, CTX)["rows"][0]
    assert row["fingerprint"] == other.fingerprint and not row["registered"]
    changed.step(at(15, 30, day=day), q, full_record_on(day))
    (gap,) = [t for t in changed.message(at(15, 31, day=day), q, CTX)["tally"] if t["rule"] == "gap_fade"]
    assert (gap["n"], gap["changed"]["n"]) == (0, 1)


def full_record_on(day: int):
    from obscan.strategies import Filings, prev_session_close

    return Filings([], covered=(prev_session_close(day) - 60, at(9, 15, day=day)))


def test_no_folder_keeps_nothing_and_says_so_through_its_state() -> None:
    d = desk(None)
    d.load(at(9, 0))
    assert d.loaded and d.records == []
    gap_day(d)
    assert ("gap_fade", "AAA") in d.book.signals


# ----- alerts ------------------------------------------------------------------------------------------------------
def test_alerts_group_by_strategy_and_kind_and_only_a_new_idea_is_loud() -> None:
    d = desk(None)
    _, events = gap_day(d)
    (alert,) = d.alerts(events, at(9, 2), 500_000.0, True)
    assert (alert["kind"], alert["event"], alert["rule"], alert["tier"], alert["symbol"]) == (
        "strategy", "new", "gap_fade", "high", "AAA")
    assert alert["title"] == "Gap-down rebound buy: BUY AAA by 09:07"
    assert alert["route"]["phone"]["send"] and alert["route"]["telegram"]["send"]
    assert "AAA" in alert["text"] and not alert["practice"]
    # the alert says the stop rule, the size and the idea's confidence grade, whose reasons are on the tab
    assert "no stop-loss; ₹5,00,000 a trade." in alert["text"]
    assert alert["text"].endswith("Confidence: Experimental; the reasons are on the Trading ideas tab.")
    quiet = d.alerts(events + events, at(9, 2), 500_000.0, False)
    assert len(quiet) == 1 and quiet[0]["symbols"] == ["AAA", "AAA"] and quiet[0]["symbol"] == ""
    assert not quiet[0]["route"]["phone"]["send"] and "off" in quiet[0]["route"]["phone"]["reason"]
    assert format_alert(alert).startswith("Gap-down rebound buy: BUY AAA by 09:07\n")


def test_the_1529_prices_are_kept_after_the_close_and_read_the_next_session(tmp_path) -> None:
    pb, monday = PriceBook(), DAY - 1
    pb.on_tick(Tick("AAA", at(15, 29, 10, day=monday), 101.0, cum_volume=6_000_000, atp=100.0))
    d = desk(tmp_path)
    assert not d.keep_refs(at(15, 29, 30, day=monday), pb)  # not before 15:30
    assert d.keep_refs(at(15, 31, day=monday), pb) and not d.keep_refs(at(15, 40, day=monday), pb)  # once a day
    saved = json.loads((tmp_path / "close1529.json").read_text())
    assert (saved["day"], saved["prices"], saved["values"]) == (monday, {"AAA": 101.0}, {"AAA": 60.0})
    later = desk(tmp_path)
    later.load(at(8, 55))
    refs = later.refs_for(DAY)
    assert refs is not None and refs.prices == {"AAA": 101.0} and later.refs_for(DAY + 1) is None
    assert later.message(at(9, 0), FakeQuotes({}), CTX)["refs"]["ok"]
    (tmp_path / "close1529.json").write_text("{broken")
    broken = desk(tmp_path)
    broken.load(at(8, 55))
    assert broken.refs is None
    assert not desk(None).keep_refs(at(15, 31, day=monday), PriceBook())  # no stream at 15:29: nothing kept
    unwritable = desk(tmp_path / "blocked")
    (tmp_path / "blocked").write_text("a file, not a folder")
    assert unwritable.keep_refs(at(15, 31, day=monday), pb) and unwritable.refs is not None


def test_paper_costs_are_charges_plus_slippage_and_never_under_the_researchs_17_bps() -> None:
    assert paper_cost_bps("cash") == 17.0 and paper_cost_bps("futures") == 17.0  # Rs 2 lakh: about 12 and 11
    cash = charges("cash", 20_000.0, 20_000.0) / 20_000.0 * 1e4 + 6  # charges plus 3 bps slippage a side
    assert cash == pytest.approx(16.6, abs=0.05) and paper_cost_bps("cash", 20_000.0) == 17.0  # the floor holds
    futures = round(charges("futures", 20_000.0, 20_000.0) / 20_000.0 * 1e4 + 6, 1)
    assert paper_cost_bps("futures", 20_000.0) == futures > 30  # a small futures trade pays more per rupee


def test_the_controller_reads_gaps_from_the_kept_prices_and_leaves_out_todays_splits() -> None:
    controller = Controller()
    pb = PriceBook()
    for symbol in ("AAA", "BBB"):
        pb.on_tick(Tick(symbol, at(9, 1), 100.0, prev_close=99.0))
    controller.strategies.refs = CloseRefs(DAY - 1, {"AAA": 101.0}, {})
    rt = type("Rt", (), {"prices": pb, "events": parse_events("2026-12-29 BBB split 1:2")})()
    q = controller._strategy_quotes(rt, at(9, 2))  # type: ignore[arg-type]
    assert q.stocks() == ["AAA"] and q.prev_close("AAA") == 101.0 and q.ref_1529("AAA")
    assert controller._strategy_quotes(rt, at(9, 2, day=DAY + 1)).stocks() == ["AAA", "BBB"]  # type: ignore


# ----- the tab ---------------------------------------------------------------------------------------------------
def test_the_message_shows_the_rows_with_their_running_result_and_the_rules() -> None:
    d = desk(None)
    q, _ = gap_day(d)
    q.ind, q.open = {}, {"AAA": 96.0, "NIFTY": 19800.0}
    d.step(at(9, 9), q, full_record())
    q.path = {"AAA": lambda ts: 98.0}
    msg = d.message(at(11, 0), q, CTX)
    assert (msg["type"], msg["sample"], msg["session"], msg["universe"]) == ("strategies", False, True, 96)
    (row,) = msg["rows"]
    assert (row["symbol"], row["side"], row["state_word"], row["entry"], row["entry_time"]) == (
        "AAA", "Buy", "Paper trade open", 96.0, "09:08")
    assert row["planned_exit"] == "the 15:14 close" and row["price"] == 98.0 and row["market_pct"] == -4.0
    assert row["result"]["live"] and row["result"]["net_bps"] == pytest.approx(198.3, abs=0.1)
    assert row["result"]["rupees"] == round(row["result"]["net_bps"] / 1e4 * 500_000)
    assert [(r["key"], r["label"], r["exit"]) for r in msg["rules"]] == [
        ("results_short", "works (backtest)", "the 15:14 close"),
        ("gap_fade", "paper-trade", "the 15:14 close")]
    assert [r["fingerprint"] for r in msg["rules"]] == [REGISTERED["results_short"], REGISTERED["gap_fade"]]
    assert row["fingerprint"] == d.book.fingerprint("gap_fade", 10.0) and not row["registered"]
    assert msg["registered"]["fingerprints"] == REGISTERED and "29 Dec 2026" in msg["registered"]["note"]
    assert "15:15 to 15:26" in msg["exit_note"] and "MIS" in msg["exit_note"]
    shadow = {e["key"]: e for e in msg["shadow"]["experiments"]}
    assert set(shadow) == {"wing_ratio", "eve_condor"} and not any(e["pending"] for e in shadow.values())
    assert shadow["eve_condor"]["window"] == "04 Jan 15:20"  # 28 Dec's has passed
    assert shadow["wing_ratio"]["window"] == "29 Dec 12:01-14:51"
    assert shadow["wing_ratio"]["code"] == "SHADOW_WING_RATIO"
    assert msg["news"]["state"] == "ok" and msg["nifty"]["source"] == "index"
    assert msg["market"] == {"gap_pct": -4.0, "stocks": 1, "note": "the median of 1 liquid stocks"}
    assert not msg["refs"]["ok"] and "official close" in msg["refs"]["note"]
    assert msg["costs"]["round_trip_bps"] == 17.0 and "never less than the research's 17 bps" in msg["costs"]["note"]
    assert d.message(at(11, 0, day=DAY + 1), q, CTX)["rows"] == []  # yesterday's rows go with the day
    none = d.message(at(11, 0), None, replace(CTX, feed="none"))
    assert "log in to Upstox or Kite" in none["phase"] and none["rows"][0]["price"] is None
    kite = d.message(at(11, 0), q, replace(CTX, feed="kite"))
    assert "09:08" in kite["feed"]["note"]


def test_the_news_line_says_why_a_night_is_not_counted() -> None:
    def view(**kw) -> dict:
        return news_view(replace(CTX, **kw), at(9, 8))
    assert view(news="off")["state"] == "off"
    assert view(news="no_nse")["state"] == "no_nse"
    assert view(covered=None)["state"] == "none"
    assert view(covered=(NIGHT + 3600, at(9, 1)))["state"] == "gap"
    stale = view(covered=(NIGHT - 60, at(8, 40)))
    assert stale["state"] == "stale" and "08:40" in stale["note"]
    assert view()["state"] == "ok"


def test_practice_shows_made_up_rows_and_keeps_nothing() -> None:
    d = desk(None)
    msg = d.message(at(11, 0), None, replace(CTX, feed="sim"))
    assert msg["sample"] and msg["practice"]
    assert {r["symbol"] for r in msg["rows"]} == {"EXAMPLE-A", "EXAMPLE-B", "EXAMPLE-C"}
    assert all(r["made_up"] for r in msg["rows"])
    by = {r["symbol"]: r for r in msg["rows"]}
    assert by["EXAMPLE-B"]["registered"] and by["EXAMPLE-A"]["registered"]
    assert by["EXAMPLE-C"]["state"] == "dropped" and "below -0.09%" in by["EXAMPLE-C"]["note"]
    assert msg["shadow"]["experiments"] and msg["registered"]["fingerprints"] == REGISTERED
    for row in msg["rows"]:  # their filings fall in the night before, as real ones would
        for f in row["filings"]:
            assert "Dec" in f["time"]
    assert d.book.signals == {} and d.records == []
    assert "Practice: the rows are made up." in strategies_text({**msg, "enabled": True})


def test_each_moment_of_the_day_and_each_event_has_its_own_words() -> None:
    from obscan.strategydesk import event_line, phase_text

    d = desk(None)
    said = [phase_text(at(hh, mm, ss), d.book) for hh, mm, ss in ((8, 30, 0), (9, 1, 0), (9, 3, 0), (9, 7, 30),
                                                                     (9, 10, 0))]
    assert [line.split(" ")[0] for line in said] == ["Waiting", "Pre-open:", "Pre-open:", "The", "Waiting"]
    assert "09:07" in said[2] and "about 09:08" in said[3]
    d.book.locked = True
    assert phase_text(at(9, 12), d.book).startswith("Auction done") and "09:15" in phase_text(at(9, 12), d.book)
    assert phase_text(at(11, 0), d.book).startswith("Session open") and "15:14 close" in phase_text(at(15, 14),
                                                                                                         d.book)
    assert "records the 15:29 prices" in phase_text(at(15, 20), d.book)  # exits are done: keep it running
    assert phase_text(at(15, 40), d.book).startswith("Session closed")
    assert phase_text(at(11, 0, day=DAY - 3), d.book).startswith("No session today")  # a Saturday

    q, ((_, new),) = gap_day(desk(None))
    assert event_line("new", new, 500_000.0).startswith("BUY AAA at the auction price (indicative 96.50).")
    assert "First seen 09:02" in event_line("late", new, 500_000.0)
    opened = replace(new, state=OPEN, entry=96.0)
    assert event_line("entered", opened, 500_000.0).startswith("AAA: buy at 96.00")
    dropped = replace(new, state=DROPPED, note="the auction opened 1.2% away, outside the rule")
    assert event_line("dropped", dropped, 500_000.0) == "AAA: the auction opened 1.2% away, outside the rule."
    closed = replace(opened, state=CLOSED, exit=97.0, cost_bps=10.0)
    assert event_line("closed", closed, 500_000.0) == ("AAA: buy 96.00, out 97.00: +94 bps after costs (+₹4,710 on "
                                                       "₹5,00,000).")
    from obscan.strategydesk import indian
    assert [indian(v) for v in (0, 999, 1000, 200_000, 1_234_567, 98_765_432.4)] == [
        "0", "999", "1,000", "2,00,000", "12,34,567", "9,87,65,432"]
    unchecked = replace(new, checked=False, check_note="news is off")
    assert event_line("new", unchecked, 500_000.0).endswith("Not counted: news is off.")


def test_a_folder_that_cannot_be_written_loses_the_record_not_the_day(tmp_path, caplog) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the folder should be")
    d = desk(blocked)
    q, events = gap_day(d)
    assert [k for k, _ in events] == ["new"] and "could not save the day" in caplog.text
    q.ind, q.open = {}, {"AAA": 96.0, "NIFTY": 19800.0}
    d.step(at(9, 9), q, full_record())
    q.path = {"AAA": lambda ts: 97.0}
    assert [k for k, _ in d.step(at(15, 30), q, full_record())] == ["closed"]
    assert len(d.records) == 1 and "could not save a paper trade" in caplog.text


def test_every_idea_carries_its_trade_in_plain_words_its_fit_its_grade_and_the_evidence() -> None:
    d = desk(None)
    q, _ = gap_day(d)
    q.path = {"NIFTY": lambda ts: 20012.4}  # NIFTY's price now, for the shadow ideas' strikes
    msg = d.message(at(9, 3), q, CTX)
    (aaa,) = msg["rows"]
    assert aaa["how"].startswith("Buy AAA in the pre-open: order between 09:00 and 09:07")
    assert aaa["grade"]["grade"] == "Experimental" and [m["state"] for m in aaa["grade"]["marks"]][:2] == [
        "pass", "fail"]
    assert (aaa["grade"]["passed"], aaa["grade"]["checks"], aaa["grade"]["na"]) == (1, 5, 1)  # 4 failed checks
    assert aaa["fit"][0]["text"].startswith("Inside the rule as tested: gap -3.5%, the market -3.5%")
    rules = {r["key"]: r for r in msg["rules"]}
    assert rules["gap_fade"]["name"] == "Gap-down rebound buy" and rules["gap_fade"]["grade"]["grade"] == \
        "Experimental"
    assert rules["results_short"]["grade"]["grade"] == "Medium"  # nothing today, so today is not known to match
    assert rules["results_short"]["evidence"]["periods"][1]["net"] == "+69 bps"
    assert rules["results_short"]["forward"] == {"state": "unknown", "text": "No counted paper trade yet."}
    assert rules["gap_fade"]["how"].endswith("Size ₹5,00,000 a trade, at most 5 a day.")
    experiments = {e["key"]: e for e in msg["shadow"]["experiments"]}
    assert {k: e["grade"]["grade"] for k, e in experiments.items()} == {"eve_condor": "Experimental",
                                                                        "wing_ratio": "Experimental"}
    assert experiments["eve_condor"]["name"] == "Expiry-eve range trade (condor)"
    assert experiments["wing_ratio"]["name"] == "Expiry-day option skew buy"
    assert experiments["wing_ratio"]["how"].endswith("With NIFTY at 20,012 now: the 19900 call or the 20100 put.")
    assert experiments["eve_condor"]["fit"][0]["state"] in ("pass", "unknown")
    assert experiments["eve_condor"]["evidence"]["code"] == "SHADOW_EVE_CONDOR"
    assert msg["grade_rule"][0].startswith("High: positive after costs in both periods")
    assert d.message(at(9, 3), None, CTX)["rules"][0]["how"]  # no quotes: the rules still say their trade


def test_telegram_gets_the_tab_in_one_message() -> None:
    d = desk(None)
    gap_day(d)
    text = strategies_text({**d.message(at(9, 3), FakeQuotes({}), CTX), "enabled": True})
    assert ("Gap-down rebound buy, paper-trade, Experimental confidence, 1 of 5 checks passed, 1 does not apply "
            "(exit at the 15:14 close)") in text
    assert "Results-day short, works (backtest), Medium confidence, 5 of 5 checks passed, 1 does not apply" in text
    assert "backtest +78 bps in Feb–Dec 2024 (rules picked), +69 bps in 9 Jan 2025 – 16 Nov 2026 (untouched)" in text
    assert "every check that applies passed (no result is not a pass)" in text
    assert "two or more failed checks make it Experimental." in text
    assert "BUY AAA: idea, Experimental confidence. Buy AAA in the pre-open: order between 09:00 and 09:07" in text
    assert "Results-day short, works (backtest)" in text
    assert "Market gap -3.5% (the median of 1 liquid stocks)" in text and "Not financial advice." in text
    assert "nothing today" in text  # the results short
    assert "Registered forward test" in text and "Shadow bucket" in text and "Rules pending" not in text
    assert "Expiry-eve range trade (condor), Experimental (NIFTY options, the next day's expiry): next 04 Jan 15:20" \
        in text and "No paper trades yet." in text
    assert "SHADOW_EVE_CONDOR" not in text  # the research's codes stay in the evidence panel and the exports
    assert "Confidence (High, Medium or Experimental) follows a fixed rule" in text
    assert "15:15 to 15:26" in text
    assert strategies_text({"enabled": False}).endswith("Off in Settings, Trading ideas.")
    long = strategies_text({**d.message(at(9, 3), FakeQuotes({}), CTX), "enabled": True}, limit=200)
    assert len(long) <= 200 and long.endswith("(more in the app)\nNot financial advice.")


# ----- settings ----------------------------------------------------------------------------------------------------
def test_settings_read_clean_and_drop_the_old_extra_stocks() -> None:
    raw = {"enabled": "false", "alerts": "yes", "fno": 0, "extra": "grse, GRSE"}  # 0.18 kept extra stocks
    s = from_dict({"strategies": raw})
    assert s.strategies == StrategySettings(enabled=False, alerts=True, fno=False)
    assert from_dict({}).strategies == StrategySettings()
    updated = apply_update(Settings(), {"strategies": {"alerts": False, "extra": "GRSE"}})
    assert updated.strategies == StrategySettings(alerts=False)
    assert public_view(updated, 0)["strategies"] == {"enabled": True, "alerts": False, "fno": True, "stream": True}


def test_the_feed_also_prices_the_fno_list_when_on_and_the_rules_read_only_it() -> None:
    from obscan.live import make_feed
    from tests.fakes import FakeHttp
    from tests.helpers import ts

    assert strategy_universe(Settings()) == tuple(FNO_NAMES)
    assert strategy_universe(Settings(strategies=StrategySettings(enabled=False))) == ()
    assert strategy_universe(Settings(strategies=StrategySettings(fno=False))) == ()
    controller = Controller()
    assert controller.strategies.book.universe == frozenset(FNO_NAMES) and controller.strategies.book.fno
    now = ts(4, 10, 0)
    live = Settings(feed="upstox", symbols=("RELIANCE",), index_members=False).with_auth(
        "upstox", api_key="k", access_token="t", token_time=now - 60)
    feed = make_feed(live, FakeHttp(), now=now, also=("GRSE", "RELIANCE", "GRSE"))
    assert feed.extras == ["INDIAVIX", "GRSE"]  # a watchlist stock is not priced twice


# ----- news into filings ----------------------------------------------------------------------------------------
def test_the_controller_builds_the_nights_filings_from_the_news_record(tmp_path) -> None:
    from obscan.settings import SettingsStore

    controller = Controller(store=SettingsStore(tmp_path / "settings.json"))
    assert controller._night_filings(at(9, 1)) is None  # news off: nothing can be checked
    book = controller._news_books["live"]
    items = [
        NewsItem("a", "nse", FILING, "AAA Ltd", "Financial Result Updates", "https://x/a", NIGHT + 600,
                 symbols=("AAA",), recorded=NIGHT + 610),
        NewsItem("b", "et", HEADLINE, "Bharat Electronics wins Rs 500 crore order from NTPC", "", "", NIGHT + 900,
                 symbols=("BEL", "NTPC"), recorded=NIGHT + 905),
        NewsItem("c", "et", HEADLINE, "Markets may open flat", "", "", NIGHT + 900, symbols=("DDD",),
                 recorded=NIGHT + 905),
    ]
    book.items.update({i.key: i for i in items})

    class Desk:
        mode = "live"

        @staticmethod
        def coverage(key: str) -> tuple[int, int]:
            return (NIGHT - 60, at(9, 0, 30))

    controller.news = Desk()  # type: ignore[assignment]
    filings = controller._night_filings(at(9, 1))
    assert filings is not None and filings.covered == (NIGHT - 60, at(9, 0, 30))
    got = {(f.symbol, f.kind, f.filing) for f in filings.items}
    assert got == {("AAA", "results", True)}  # news reports are left out: neither rule reads them
    assert controller._night_filings(at(9, 1, 5)) is filings  # read again only every few seconds


# ----- the controller -----------------------------------------------------------------------------------------------
def test_the_tab_answers_without_a_broker_and_practice_runs_no_strategy() -> None:
    async def body() -> tuple[dict, dict, list]:
        controller = Controller(feed_factory=sim_factory, cfg=ScannerConfig(), alert_score=50)
        before = await controller.dispatch("GET", "/api/strategies")
        await controller.start()
        msg = await controller.dispatch("GET", "/api/strategies")
        alerts = controller.strategy_step()
        await controller.stop()
        return before, msg, alerts

    before, msg, alerts = asyncio.run(body())
    assert before["feed"]["name"] == "none" and before["enabled"]
    assert msg["sample"] and msg["enabled"] and alerts == []


def test_strategy_alerts_reach_the_phone_and_telegram_even_if_one_output_fails() -> None:
    controller = Controller()
    got: list[str] = []

    def broken(alert: dict) -> None:
        raise RuntimeError("down")

    controller.sinks = [broken, lambda a: got.append(f"phone {a['title']}")]
    controller.bot = type("Bot", (), {"on_alert": staticmethod(lambda a: got.append(f"telegram {a['title']}"))})()
    controller._deliver_strategy({"title": "Gap-down rebound buy: BUY AAA by 09:07"})
    assert got == ["phone Gap-down rebound buy: BUY AAA by 09:07", "telegram Gap-down rebound buy: BUY AAA by 09:07"]
    assert controller._strategy_cost(100.0) == pytest.approx(controller._strategy_cost(5000.0))  # % of value


def test_telegram_answers_strategies() -> None:
    sent: list[str] = []
    bot = TelegramBot(type("C", (), {"send": staticmethod(lambda chat, text: sent.append(text))})(), "1",
                      lambda: None, strategies=lambda: {"enabled": False})
    assert bot._strategies_cmd([]) == "Trading ideas: two paper strategies (display and alerts, no orders)\n" \
                                      "Off in Settings, Trading ideas."
    asked = {cmd: bot.handle_update({"message": {"chat": {"id": 1}, "text": cmd}})
             for cmd in ("/ideas", "/strategies", "/signals")}
    assert set(asked.values()) == {bot._strategies_cmd([])}  # /ideas, /strategies and /signals: one answer
    plain = TelegramBot(type("C", (), {})(), "1", lambda: None)
    assert plain._strategies_cmd([]) == "The Trading ideas tab is not available here."


# ----- beside the alerts, never on their path -----------------------------------------------------------------
def test_nothing_on_the_alert_path_imports_the_strategies_and_they_import_no_news() -> None:
    pkg = Path(__file__).resolve().parents[1] / "obscan"
    todo, reached = list(ALERT_ROOTS), set()
    while todo:
        name = todo.pop()
        path = pkg / f"{name}.py"
        if name in reached or not path.exists():
            continue
        reached.add(name)
        todo.extend(_imports(path))
    assert not reached & {"strategies", "strategydesk"}, sorted(reached & {"strategies", "strategydesk"})
    assert not reached & {"shadow", "shadowview"}  # nor the shadow bucket, nor its display
    news = {"news", "newsdesk", "newsprice", "newsimpact", "newstrack", "newsthemes", "stocknames"}
    for name in ("strategies", "strategydesk", "shadow", "shadowview"):
        assert not _imports(pkg / f"{name}.py") & news, name
    assert _imports(pkg / "shadowview.py") <= {"timeutil"}  # display only: it computes from the rows it is handed
    assert "RATES_FROM_APR_2026" not in (pkg / "options.py").read_text() + (pkg / "journal.py").read_text()
    assert not _imports(pkg / "shadow.py") & {"strategies", "strategydesk"}  # it neither reads nor writes their record
    importers = {p.stem for p in pkg.glob("*.py") if _imports(p) & {"strategies", "strategydesk"}}
    assert importers == {"strategydesk", "controller", "telegram"}, importers
    assert strategydesk.SCHEMA == 1
