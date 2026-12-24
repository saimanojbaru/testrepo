"""The Signals tab around the strategy engine: saving the paper trades, the alerts, the tab's data, Telegram, the
settings, the controller's wiring, and the guard that keeps it all beside the zone alerts, never on their path."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest

from obscan import strategydesk
from obscan.config import ScannerConfig
from obscan.controller import Controller, strategy_universe
from obscan.news import FILING, HEADLINE, NewsItem
from obscan.newsimpact import order_winners
from obscan.settings import MAX_STRATEGY_EXTRA, Settings, StrategySettings, apply_update, from_dict, public_view
from obscan.stocknames import FNO_NAMES
from obscan.strategies import CLOSED, DROPPED, MISSED, OPEN
from obscan.strategydesk import Context, StrategyDesk, news_view, strategies_text
from obscan.telegram import TelegramBot, format_alert
from tests.test_controller import sim_factory
from tests.test_flow import _imports
from tests.test_news import ALERT_ROOTS
from tests.test_strategies import DAY, NIGHT, FakeQuotes, at, full_record

CTX = Context(feed="upstox", news="on", covered=(NIGHT - 60, at(9, 0, 30)), trade_value=500_000.0,
              instrument="cash", universe=96, alerts=True)


def desk(folder: Path | None) -> StrategyDesk:
    return StrategyDesk(folder, lambda price: 10.0, weights={"ZZZ": 1.0})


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
    (kind, closed), = restarted.step(at(15, 15), q, full_record())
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
    assert alert["title"] == "Auction gap fade: BUY AAA by 09:07"
    assert alert["route"]["phone"]["send"] and alert["route"]["telegram"]["send"]
    assert "AAA" in alert["text"] and not alert["practice"]
    quiet = d.alerts(events + events, at(9, 2), 500_000.0, False)
    assert len(quiet) == 1 and quiet[0]["symbols"] == ["AAA", "AAA"] and quiet[0]["symbol"] == ""
    assert not quiet[0]["route"]["phone"]["send"] and "off" in quiet[0]["route"]["phone"]["reason"]
    assert format_alert(alert).startswith("Auction gap fade: BUY AAA by 09:07\n")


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
    assert row["planned_exit"] == "15:15" and row["price"] == 98.0
    assert row["result"]["live"] and row["result"]["net_bps"] == pytest.approx(198.3, abs=0.1)
    assert row["result"]["rupees"] == round(row["result"]["net_bps"] / 1e4 * 500_000)
    assert [r["exit"] for r in msg["rules"]] == ["15:15", "15:20", "10:00"]
    assert msg["news"]["state"] == "ok" and msg["nifty"]["source"] == "index"
    assert d.message(at(11, 0, day=DAY + 1), q, CTX)["rows"] == []  # yesterday's rows go with the day
    none = d.message(at(11, 0), None, replace(CTX, feed="none"))
    assert "log in to Upstox or Kite" in none["phase"] and none["rows"][0]["price"] is None
    kite = d.message(at(11, 0), q, replace(CTX, feed="kite"))
    assert "09:08" in kite["feed"]["note"]


def test_the_news_line_says_why_a_night_is_not_counted() -> None:
    def view(**kw) -> dict:
        return news_view(replace(CTX, **kw), at(9, 5))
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
    assert phase_text(at(9, 12), d.book).startswith("Auction done")
    assert phase_text(at(11, 0), d.book).startswith("Session open")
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
                                                       "₹500,000).")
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
    assert [k for k, _ in d.step(at(15, 15), q, full_record())] == ["closed"]
    assert len(d.records) == 1 and "could not save a paper trade" in caplog.text


def test_telegram_gets_the_tab_in_one_message() -> None:
    d = desk(None)
    gap_day(d)
    text = strategies_text({**d.message(at(9, 3), FakeQuotes({}), CTX), "enabled": True})
    assert "Auction gap fade (exit 15:15)" in text and "BUY AAA" in text and "Not financial advice." in text
    assert "nothing today" in text  # the other two strategies
    assert strategies_text({"enabled": False}).endswith("Off in Settings, Signals.")
    long = strategies_text({**d.message(at(9, 3), FakeQuotes({}), CTX), "enabled": True}, limit=200)
    assert len(long) <= 200 and long.endswith("(more in the app)")


# ----- settings ----------------------------------------------------------------------------------------------------
def test_settings_read_clean_and_bound_the_extra_stocks() -> None:
    raw = {"enabled": "false", "alerts": "yes", "fno": 0, "extra": "grse, GRSE,NSE_EQ|X, nifty"}
    s = from_dict({"strategies": raw})
    assert (s.strategies.enabled, s.strategies.alerts, s.strategies.fno) == (False, True, False)
    assert s.strategies.extra == ("GRSE",)  # cleaned, one each; a raw key or an index is not a stock to add
    assert from_dict({}).strategies == StrategySettings()
    with pytest.raises(ValueError, match="at most"):
        StrategySettings(extra=tuple(f"S{i}" for i in range(MAX_STRATEGY_EXTRA + 1)))
    updated = apply_update(Settings(), {"strategies": {"alerts": False, "extra": "GRSE"}})
    assert updated.strategies == StrategySettings(alerts=False, extra=("GRSE",))
    assert public_view(updated, 0)["strategies"] == {"enabled": True, "alerts": False, "fno": True,
                                                       "extra": ["GRSE"]}


def test_the_feed_also_prices_the_fno_list_and_the_extra_stocks_when_on() -> None:
    from obscan.live import make_feed
    from tests.fakes import FakeHttp
    from tests.helpers import ts

    on = Settings(strategies=StrategySettings(extra=("GRSE", "RELIANCE")))
    universe = strategy_universe(on)
    assert universe[:len(FNO_NAMES)] == tuple(FNO_NAMES) and universe[-1] == "GRSE"
    assert len(set(universe)) == len(universe)
    assert strategy_universe(Settings(strategies=StrategySettings(enabled=False))) == ()
    assert strategy_universe(Settings(strategies=StrategySettings(fno=False, extra=("GRSE",)))) == ("GRSE",)
    now = ts(4, 10, 0)
    live = Settings(feed="upstox", symbols=("RELIANCE",), index_members=False).with_auth(
        "upstox", api_key="k", access_token="t", token_time=now - 60)
    feed = make_feed(live, FakeHttp(), now=now, also=("GRSE", "RELIANCE", "GRSE"))
    assert feed.extras == ["INDIAVIX", "GRSE"]  # a watchlist stock is not priced twice


# ----- news into filings ----------------------------------------------------------------------------------------
def test_an_order_win_names_the_winner_not_the_customer() -> None:
    filed = NewsItem("k1", "nse", FILING, "Garden Reach", "Bagging/Receiving of orders", "", NIGHT + 60,
                     symbols=("GRSE",))
    head = NewsItem("k2", "et", HEADLINE, "Ion Exchange bags order from Adani Power worth Rs 200 crore", "", "",
                    NIGHT + 60, symbols=("IONEXCHANG", "ADANIPOWER", "NIFTY"))
    assert order_winners(filed) == ("GRSE",)
    assert order_winners(head) == ("IONEXCHANG",)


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
    assert got == {("AAA", "results", True), ("BEL", "order", False)}  # an ordinary headline is not a filing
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
    controller._deliver_strategy({"title": "Auction gap fade: BUY AAA by 09:07"})
    assert got == ["phone Auction gap fade: BUY AAA by 09:07", "telegram Auction gap fade: BUY AAA by 09:07"]
    assert controller._strategy_cost(100.0) == pytest.approx(controller._strategy_cost(5000.0))  # % of value


def test_telegram_answers_strategies() -> None:
    sent: list[str] = []
    bot = TelegramBot(type("C", (), {"send": staticmethod(lambda chat, text: sent.append(text))})(), "1",
                      lambda: None, strategies=lambda: {"enabled": False})
    assert bot._strategies_cmd([]) == "Signals: three paper strategies (display and alerts, no orders)\n" \
                                      "Off in Settings, Signals."
    plain = TelegramBot(type("C", (), {})(), "1", lambda: None)
    assert plain._strategies_cmd([]) == "The Signals tab is not available here."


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
    news = {"news", "newsdesk", "newsprice", "newsimpact", "newstrack", "newsthemes", "stocknames"}
    for name in ("strategies", "strategydesk"):
        assert not _imports(pkg / f"{name}.py") & news, name
    importers = {p.stem for p in pkg.glob("*.py") if _imports(p) & {"strategies", "strategydesk"}}
    assert importers == {"strategydesk", "controller", "telegram"}, importers
    assert strategydesk.SCHEMA == 1
