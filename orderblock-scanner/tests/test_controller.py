"""Controller routes, the desktop server's request guard, and the Android bridge module."""

import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from obscan import __version__, mobile
from obscan.config import ScannerConfig
from obscan.controller import ApiError, Controller
from obscan.evidence import FITNESS_BADGE
from obscan.feeds.simulator import SimulatedFeed
from obscan.server import create_app
from obscan.settings import Settings, SettingsStore, TelegramSettings
from tests.fakes import FakeHttp
from tests.helpers import ts

TOKEN = "123456789:AAH" + "x" * 32


def sim_factory():
    return SimulatedFeed(symbols=["AAA", "BBB"], seed=3, warmup_days=2, speed=1e9, live_days=1)


async def settle(controller, status=("ended",), timeout=20.0):
    deadline = time.time() + timeout
    while controller.runtime.status not in status and time.time() < deadline:
        await asyncio.sleep(0.02)
    assert controller.runtime.status in status


def run(coro):
    return asyncio.run(coro)


def test_dispatch_read_routes():
    async def body():
        controller = Controller(feed_factory=sim_factory, cfg=ScannerConfig(), alert_score=50)
        await controller.start()
        await settle(controller)
        meta = await controller.dispatch("GET", "/api/meta")
        assert meta["symbols"] == ["AAA", "BBB"] and meta["feed_error"] is None
        assert meta["version"] == __version__
        evidence = await controller.dispatch("GET", "/api/evidence")
        assert evidence["fitness"].startswith("Stock-zone context with a negative option expectancy, estimated")
        assert "Do not trade it with money" in evidence["fitness"]
        assert evidence["badge"] == FITNESS_BADGE and evidence["instrument"] == "options"
        assert [g["grade"] for g in evidence["grades"]] == ["A", "B", "C"]
        assert all(r["mean_r"] < 0 for r in evidence["net"])  # negative after costs, every stop pooled
        assert all(r["mean_r"] < 0 for r in evidence["options"] if r["spread_pct"] >= 1)
        assert {r["spread_pct"] for r in evidence["options"]} == {0.5, 1, 2}  # a sensitivity grid, not a quote
        assert [s["label"] for s in evidence["samples"]][0].startswith("Held-out stocks, design year")
        assert {r["spread_bps"] for r in evidence["sensitivity"]} == {1, 2, 3}
        assert len(evidence["iv_noise"]) == 3 and evidence["oc_options"][0]["mean_r"] < 0
        assert evidence["plan_rr"] == 2.0 and evidence["card_vs_2r"]["n"] > 0
        assert evidence["protocol"]["registered"] == "2026-12-13" and evidence["protocol"]["n"] == 0
        # 0.11.0: the risk profile in use, the three choices with their measured records, every factor and its test
        assert evidence["profile"]["key"] == "tested" and evidence["profile"]["trades_today"] >= 0
        assert [p["key"] for p in evidence["profile_choices"]] == ["careful", "tested", "bold"]
        assert all(p["basis"] == "futures" for p in evidence["profile_choices"])  # options: no history to replay
        assert {f["group"] for f in evidence["factors"]} == {"decides", "context", "not measured"}
        assert len(evidence["factor_tests"]) == 15 and evidence["factor_z_select"] > 2.5
        assert all(abs(t["design"][1]) < evidence["factor_z_select"] for t in evidence["factor_tests"])  # none passed
        # 0.9.1: every other alert kind, what index option buyers paid, and the option levels, each tested
        assert {r["key"] for r in evidence["alert_tests"]} >= {"index_sweep", "index_breakout", "stock_sweep"}
        assert all(r["horizon_min"] == 30 for r in evidence["alert_tests"])
        assert evidence["vix_test"]["ratio"] < 1 and 0 < evidence["vix_test"]["won"] < 0.5
        chain = {r["symbol"]: r for r in evidence["chain_tests"]}
        assert set(chain) == {"NIFTY", "BANKNIFTY"} and chain["NIFTY"]["straddle"][0] < 1
        assert all(r["max_pain_pct"] >= r["atm_pct"] for r in chain.values())  # max pain no nearer than the money
        assert (await controller.dispatch("GET", "/api/hello"))["type"] == "hello"
        rows = (await controller.dispatch("GET", "/api/overview?min_score=10"))["rows"]
        assert [r["symbol"] for r in rows] == ["AAA", "BBB"]
        chart = await controller.dispatch("GET", "/api/chart/AAA?tf=15&limit=20")
        assert len(chart["bars"]) == 20
        assert "alerts" in await controller.dispatch("GET", "/api/alerts?limit=5")
        errors = {}
        for method, path in [("GET", "/api/chart/ZZZ"), ("GET", "/api/chart/AAA?tf=7"),
                             ("GET", "/api/overview?min_score=x"), ("GET", "/api/alerts?limit=0"),
                             ("GET", "/api/nope"), ("PUT", "/api/meta"), ("GET", "/api/settings"),
                             ("POST", "/api/settings"), ("POST", "/api/nope")]:
            with pytest.raises(ApiError) as info:
                await controller.dispatch(method, path)
            errors[path if method != "PUT" else "PUT"] = info.value.status
        await controller.stop()
        return errors

    assert run(body()) == {"/api/chart/ZZZ": 404, "/api/chart/AAA?tf=7": 400, "/api/overview?min_score=x": 400,
                           "/api/alerts?limit=0": 400, "/api/nope": 404, "PUT": 405, "/api/settings": 404}


def test_settings_show_each_profiles_record_for_the_instrument_chosen(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")

    async def body():
        controller = Controller(store=store, http=FakeHttp({}))
        await controller.start()
        view = await controller.dispatch("GET", "/api/settings")
        choices = {c["key"]: c for c in view["profile_choices"]}
        assert set(choices) == {"careful", "tested", "bold"}
        assert choices["careful"]["basis"] == "futures" and choices["careful"]["rupees"] is None  # options: futures
        assert "lost money after costs" in choices["careful"]["record"]
        view = await controller.dispatch("POST", "/api/settings",
                                         {"notify": {"instrument": "cash", "risk_per_trade": 1000}})
        careful = next(c for c in view["profile_choices"] if c["key"] == "careful")
        assert careful["basis"] == "cash" and careful["rupees"]["day_limit"] == -2000
        await controller.stop()

    run(body())


def test_settings_login_and_telegram_routes(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    http = FakeHttp({
        "/session/token": {"status": "success", "data": {"access_token": "KT"}},
        "/instruments/": b"instrument_token,tradingsymbol\n1,AAA\n",
        "/getUpdates": {"ok": True, "result": [{"update_id": 1, "message": {"chat": {"id": 7, "first_name": "Me"},
                                                                            "text": "/start"}}]},
        "/sendMessage": {"ok": True, "result": {}},
    })

    async def body():
        controller = Controller(store=store, http=http)
        await controller.start()
        assert controller.runtime.feed.name == "simulated"
        view = await controller.dispatch("GET", "/api/settings")
        assert view["feed"] == "sim" and not view["kite"]["logged_in"]
        with pytest.raises(ApiError) as info:
            await controller.dispatch("POST", "/api/login/url", {"broker": "kite"})
        assert info.value.status == 400  # no API key yet
        with pytest.raises(ApiError):
            await controller.dispatch("POST", "/api/login/url", {"broker": "angel"})
        view = await controller.dispatch("POST", "/api/settings", {
            "symbols": "aaa", "kite": {"api_key": "k", "api_secret": "s"},
            "telegram": {"bot_token": TOKEN, "enabled": True}})
        assert view["symbols"] == ["AAA"] and view["kite"]["has_secret"]
        url = (await controller.dispatch("POST", "/api/login/url", {"broker": "kite"}))["url"]
        assert "api_key=k" in url
        view = await controller.dispatch("POST", "/api/login/complete",
                                         {"broker": "kite", "redirect": "https://127.0.0.1/x?request_token=r"})
        assert view["kite"]["logged_in"] and view["feed"] == "kite"
        assert store.load().kite.access_token == "KT"
        assert controller.runtime.feed.name == "kite"
        chats = await controller.dispatch("POST", "/api/telegram/detect", {})
        assert chats == {"chats": [{"chat_id": "7", "name": "Me"}]}
        with pytest.raises(ApiError):
            await controller.dispatch("POST", "/api/telegram/test", {})  # no chat id yet
        await controller.dispatch("POST", "/api/settings", {"telegram": {"chat_id": "7"}})
        assert controller.bot is not None and controller.bot.chat_id == "7"
        assert await controller.dispatch("POST", "/api/telegram/test", {}) == {"ok": True}
        assert await controller.dispatch("POST", "/api/restart", {}) == {"ok": True}
        await controller.stop()

    run(body())


def test_expired_login_shows_needs_setup(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    store.save(Settings(feed="upstox").with_auth("upstox", access_token="old", token_time=ts(0, 9, 0)))

    async def body():
        controller = Controller(store=store)
        await controller.start()
        rt = controller.runtime
        assert rt.status == "needs setup" and "expired" in rt.error and rt.feed.name == "idle"
        assert (await controller.dispatch("GET", "/api/meta"))["error"] == rt.error
        await controller.stop()

    run(body())


def test_telegram_without_valid_token_is_skipped(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    store.save(Settings(telegram=TelegramSettings(bot_token="bad", chat_id="1", enabled=True)))
    controller = Controller(store=store)
    assert controller._make_bot(store.load()) is None
    with pytest.raises(ApiError):
        controller._telegram_client(Settings())


# ----- desktop server guard ----------------------------------------------------------------
def test_server_guard_and_settings(tmp_path):
    app = create_app(sim_factory, ScannerConfig(), alert_score=50, store=SettingsStore(tmp_path / "s.json"))
    with TestClient(app) as client:
        assert client.get("/api/settings").json()["feed"] == "sim"
        assert client.get("/api/meta", headers={"host": "evil.example:8000"}).status_code == 403
        assert client.post("/api/restart", content="{}", headers={"content-type": "text/plain"}).status_code == 403
        cross = client.post("/api/restart", json={}, headers={"origin": "https://evil.example"})
        assert cross.status_code == 403
        same = client.post("/api/settings", json={"alert_score": 55}, headers={"origin": "http://testserver"})
        assert same.status_code == 200 and same.json()["alert_score"] == 55
        assert client.post("/api/settings", content="[1]", headers={"content-type": "application/json"}
                           ).status_code == 400
        assert client.post("/api/settings", content="{bad", headers={"content-type": "application/json"}
                           ).status_code == 400
        assert client.post("/api/settings", json={"feed": "bogus"}).status_code == 400
        assert client.get("/api/chart/NOPE").status_code == 404


# ----- Android bridge ------------------------------------------------------------------------
class Listener:
    def __init__(self):
        self.messages, self.alerts = [], []
        self.got_message = threading.Event()

    def onMessage(self, text):  # noqa: N802 - Java-style name, called from Kotlin
        self.messages.append(json.loads(text))
        self.got_message.set()

    def onAlert(self, text):  # noqa: N802
        self.alerts.append(json.loads(text))

    def onStatus(self, text):  # noqa: N802
        pass


def test_mobile_host_bridge(tmp_path, monkeypatch):
    monkeypatch.setattr("obscan.mobile.START_TIMEOUT_SEC", 20)
    listener = Listener()
    assert json.loads(mobile.request("GET", "/api/meta"))["status"] == 503
    assert mobile.status_line() == "stopped"
    mobile.set_foreground(True)  # no-op before start
    mobile.start(str(tmp_path), listener)
    try:
        mobile.start(str(tmp_path), listener)  # second start is ignored
        meta = json.loads(mobile.request("get", "/api/meta"))
        assert meta["status"] == 200 and meta["body"]["feed"] == "simulated"
        assert json.loads(mobile.request("GET", "/api/nope"))["status"] == 404
        assert json.loads(mobile.request("POST", "/api/settings", "{oops"))["status"] == 400
        assert json.loads(mobile.request("POST", "/api/settings", "[1]"))["status"] == 400
        saved = json.loads(mobile.request("POST", "/api/settings", json.dumps({"symbols": "AAA,BBB"})))
        assert saved["status"] == 200 and saved["body"]["symbols"] == ["AAA", "BBB"]
        assert (tmp_path / "settings.json").is_file()
        mobile.set_foreground(True)
        assert listener.got_message.wait(10)  # live pushes reach the screen
        mobile.set_foreground(False)
        assert mobile.status_line().startswith("simulated:")
        assert mobile.login_needed() == ""  # Auto-run's 08:30 reminder: the simulator needs no broker login
    finally:
        mobile.stop()
    assert mobile.status_line() == "stopped"


def test_mobile_start_returns_once_the_engine_runs_not_after_the_warm_up(tmp_path, monkeypatch):
    # A slow phone or a long watch list can make the first warm-up step take longer than the app
    # waits for start(); the engine counts as started once its tasks exist.
    monkeypatch.setattr("obscan.mobile.START_TIMEOUT_SEC", 5)
    release = threading.Event()

    async def start_with_a_long_warm_up(self):
        async def warm_up():
            release.wait(15)  # holds the loop, like a long synchronous warm-up step

        self._tasks = [asyncio.create_task(warm_up())]

    monkeypatch.setattr(Controller, "start", start_with_a_long_warm_up)
    host = mobile.MobileHost(str(tmp_path), Listener())
    try:
        host.start()  # raised "engine did not start" while the warm-up still held the loop
    finally:
        release.set()
        host.stop()


def test_mobile_host_forwards_alerts_and_survives_listener_errors(tmp_path):
    class Broken(Listener):
        def onMessage(self, text):  # noqa: N802
            raise RuntimeError("webview gone")

        def onAlert(self, text):  # noqa: N802
            raise RuntimeError("no notification permission")

    touch = {"kind": "zone_touched", "text": "y", "route": {"phone": {"send": True, "reason": "high"}}}
    host = mobile.MobileHost(str(tmp_path), Broken())
    host._on_alert(touch)  # must not raise
    good = Listener()
    host = mobile.MobileHost(str(tmp_path), good)
    host._on_alert(touch)
    host._on_alert({"kind": "BOS", "text": "minor", "route": {"phone": {"send": False, "reason": "low"}}})
    host._on_alert({**touch, "practice": True})
    assert good.alerts[0] == touch and len(good.alerts) == 2
    assert good.alerts[1]["text"] == "[Practice] y"
    plan = {**touch, "direction": "bull", "entry": 100.0, "stop": 99.0, "target": 102.0, "plan": "Grade A"}
    host._on_alert(plan)  # the notification gets the plan in plain words to lead with
    assert good.alerts[2]["plain"].startswith("Buy idea: get in near ₹100.00") and "plain" not in plan
    assert host.status_line() == "starting"
    host.stop()  # never started: no error


def test_priority_journal_and_record_routes(tmp_path):
    async def body():
        store = SettingsStore(tmp_path / "settings.json")
        store.save(Settings(feed="sim", symbols=("AAA", "BBB")))
        controller = Controller(store=store, feed_factory=sim_factory, cfg=ScannerConfig(), alert_score=50)
        await controller.start()
        await settle(controller)
        rt = controller.runtime
        alerts = list(rt.alerts)
        assert alerts and all(a["tier"] in ("low", "medium", "high", "critical") and a["why"] for a in alerts)
        assert all(set(a["route"]) == {"phone"} and a["practice"] for a in alerts)
        planned = [a for a in alerts if a.get("plan")]
        assert all(a["entry"] is not None and a["stop"] is not None for a in planned)
        for a in planned:  # what an auditor needs to re-score an alert: checks, stop width, costs
            assert set(a["checks"]) == {"time", "tf_low", "vwap", "room", "fresh"} and a["risk_bps"] > 0
            assert set(a["costs"]["rows"]) >= {"futures", "cash"} and a["direction"] in ("bull", "bear")
            assert a["events"] == []  # no events entered
            risk = abs(a["entry"] - a["stop"])  # the plan's exit is the tested 2R
            assert a["target"] == pytest.approx(a["entry"] + (2 if a["direction"] == "bull" else -2) * risk)
            assert "(2R, as tested)" in a["plan"] and isinstance(a["levels"], list)
        rec = await controller.dispatch("GET", "/api/record")
        assert set(rec) == {"record", "practice", "other_kind", "options", "practice_options", "open", "protocol",
                            "instrument"}
        assert rec["instrument"] == "options" and rec["protocol"]["decision"] == "continue" and rec["practice"]
        assert rec["protocol"]["n"] == 0  # simulated trades never count toward the forward test
        health = await controller.dispatch("GET", "/api/health")
        assert health["practice"] and health["journal"] and health["channels"] == ["phone"]
        assert len(health["config_hash"]) == 12 and health["weights_version"] and health["schema"] == 2
        assert "gaps_last_hour" in health and "clock_skew_sec" in health
        assert health["gaps_last_30m"] == 0 and health["cuts_today"] == 0 and isinstance(health["large_gaps"], list)
        assert health["price_jumps"] == [] and health["history_cache"] is None  # the simulator has no cache
        days = (await controller.dispatch("GET", "/api/journal"))["days"]
        assert days
        rows = [r for d in days for r in (await controller.dispatch("GET", f"/api/journal?day={d}"))["rows"]]
        kinds = {r["kind"] for r in rows}  # simulated alerts carry simulated dates, the session today's
        assert {"session", "alert"} <= kinds
        session = next(r for r in rows if r["kind"] == "session")
        assert session["config_hash"] == health["config_hash"] and session["v"] == 2 and session["app"]
        if planned:  # every plan alert either finished or is still open
            assert len([r for r in rows if r["kind"] == "outcome"]) + rt.tracker.pending() >= 1
        snooze = await controller.dispatch("POST", "/api/notify/snooze", {"symbol": "aaa", "minutes": 15})
        assert snooze["symbol"] == "AAA" and rt.routers["phone"].snoozed["AAA"] == snooze["until"]
        errors = []
        for path, payload in [("/api/notify/snooze", {}), ("/api/notify/snooze", {"symbol": "A", "minutes": "x"}),
                              ("/api/notify/snooze", {"symbol": "A", "minutes": 0})]:
            with pytest.raises(ApiError) as info:
                await controller.dispatch("POST", path, payload)
            errors.append(info.value.status)
        for path in ("/api/flip/NIFTY", "/api/flip/NIFTY?points=x"):
            with pytest.raises(ApiError) as info:
                await controller.dispatch("GET", path)
            errors.append(info.value.status)
        await controller.dispatch("POST", "/api/settings", {"notify": {"level": "critical", "muted": "bbb"}})
        assert controller.runtime.routers["phone"].prefs.level == "critical"
        assert controller.runtime.routers["phone"].prefs.muted == frozenset({"BBB"})
        settings_rows = [r for r in controller.journal.rows("settings")]
        assert settings_rows[-1]["changed"] == ["notify.level", "notify.muted"]
        await controller.stop()
        return errors

    assert run(body()) == [400, 400, 400, 404, 400]


def test_journal_route_without_a_store():
    async def body():
        controller = Controller(feed_factory=sim_factory, cfg=ScannerConfig(), alert_score=50)
        await controller.start()
        with pytest.raises(ApiError) as info:
            await controller.dispatch("GET", "/api/journal")
        await controller.stop()
        return info.value.status

    assert run(body()) == 404


def test_board_and_research_routes_with_the_journal(tmp_path):
    """The Board and Research tabs over a simulated session: shapes, the banner, CSV export, and bad input."""
    async def body():
        store = SettingsStore(tmp_path / "settings.json")
        store.save(Settings(feed="sim", symbols=("AAA", "BBB")))
        controller = Controller(store=store, feed_factory=sim_factory, cfg=ScannerConfig(), alert_score=50)
        await controller.start()
        await settle(controller)
        rt = controller.runtime
        assert rt.trade_index is controller.trade_index is not None
        board = await controller.dispatch("GET", "/api/board")
        assert board["type"] == "board" and board["footer"] == "Not a tested signal. Paper only. See evidence screen."
        assert set(board["counts"]) == {"actionable", "watch", "context", "expired"} and board["practice"]
        touches = [r for r in board["rows"] if r["source"] == "touch"]
        assert touches and board["session"] == "after 15:25"  # the simulated day has run to its close
        assert all(r["class"] == "expired" and r["result"]["status"] == "closed" for r in touches)
        assert all(r["verdict"]["text"] and r["time"]["enter_text"].startswith("Enter by ") for r in touches)
        review = await controller.dispatch("GET", "/api/review?limit=3")
        assert review["banner"].startswith("This tab is for research. The forward test is running.")
        assert review["finished"] == len(touches) and len(review["trades"]) == min(3, len(touches))
        assert review["practice"] and review["trades"][0]["stock_r"] is not None
        exported = await controller.dispatch("GET", "/api/review/export?what=slices")
        assert exported["mime"] == "text/csv" and exported["filename"].startswith("obscan-research-slices-")
        assert exported["csv"].splitlines()[0].startswith("factor,slice,n,")
        trades = await controller.dispatch("GET", "/api/review/export")
        assert trades["filename"].startswith("obscan-research-trades-")
        n_rows = len(trades["csv"].splitlines()) - 1
        assert n_rows == review["finished"] > len(review["trades"])  # the export takes every finished trade
        errors = []
        for path in ("/api/review?limit=0", "/api/review?limit=x", "/api/review/export?what=all"):
            with pytest.raises(ApiError) as info:
                await controller.dispatch("GET", path)
            errors.append(info.value.status)
        await controller.stop()
        return errors

    assert run(body()) == [400, 400, 400]


def test_research_route_without_a_journal_still_answers():
    async def body():
        controller = Controller(feed_factory=sim_factory, cfg=ScannerConfig(), alert_score=50)
        await controller.start()
        await settle(controller)
        assert controller.trade_index is None
        review = await controller.dispatch("GET", "/api/review")
        board = await controller.dispatch("GET", "/api/board")
        await controller.stop()
        return review, board

    review, board = run(body())
    assert review["banner"].startswith("This tab is for research.") and board["type"] == "board"
