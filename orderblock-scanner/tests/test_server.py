import asyncio
import json
import time

from fastapi.testclient import TestClient

from obscan.config import ScannerConfig
from obscan.feeds.simulator import SimulatedFeed
from obscan.models import Heartbeat, Tick
from obscan.server import Hub, Runtime, create_app
from tests.helpers import ts


def wait_for(client, status=("live", "ended"), timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        meta = client.get("/api/meta").json()
        if meta["status"] in status:
            return meta
        time.sleep(0.05)
    raise AssertionError(f"server stuck in {meta['status']}")


def make_client():
    def factory():
        return SimulatedFeed(symbols=["AAA", "BBB"], seed=3, warmup_days=2, speed=1e9, live_days=1)

    return TestClient(create_app(factory, ScannerConfig(), alert_score=50))


def test_rest_endpoints():
    with make_client() as client:
        meta = wait_for(client, status=("ended",))
        assert meta["simulated"] and meta["symbols"] == ["AAA", "BBB"] and meta["timeframes"] == [5, 15]
        overview = client.get("/api/overview?min_score=0").json()
        assert {r["symbol"] for r in overview["rows"]} == {"AAA", "BBB"}
        assert all(r["price"] for r in overview["rows"])
        chart = client.get("/api/chart/AAA?tf=15&limit=50").json()
        assert len(chart["bars"]) == 50 and chart["tf"] == 15 and chart["zones"]
        assert {"factors", "score", "state"} <= set(chart["zones"][0])
        assert client.get("/api/chart/NOPE").status_code == 404
        assert client.get("/api/chart/AAA?tf=7").status_code == 400
        assert client.get("/api/chart/AAA?limit=1").status_code == 400
        assert client.get("/api/overview?min_score=500").status_code == 400
        alerts = client.get("/api/alerts?limit=5").json()["alerts"]
        assert 0 < len(alerts) <= 5 and {"symbol", "text", "severity"} <= set(alerts[0])
        assert "obscan" in client.get("/").text
        assert client.get("/static/vendor/lightweight-charts.standalone.production.js").status_code == 200


def test_websocket_hello_then_pulse_with_paths():
    with make_client() as client:
        wait_for(client)
        with client.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["type"] == "hello" and hello["meta"]["feed"] == "simulated"
            pulse = ws.receive_json()
            assert pulse["type"] == "pulse" and len(pulse["tiles"]) == 2
            assert set(pulse["paths"]) == {t["symbol"] for t in pulse["tiles"]}
            for t in pulse["tiles"]:  # information only: turnover over the warm-up and the exchange tick
                assert set(t["liquidity"]) == {"adtv_cr", "tick", "tick_bps", "flags"}
                assert t["liquidity"]["adtv_cr"] > 0 and t["liquidity"]["tick"] > 0


def test_hub_drops_oldest_for_slow_clients():
    hub = Hub()
    q = hub.register()
    for i in range(2100):
        hub.broadcast({"i": i})
    assert q.qsize() == 2000
    assert json.loads(q.get_nowait())["i"] == 100
    hub.unregister(q)
    hub.broadcast({"i": -1})
    assert hub.size == 0


class StaticFeed:
    name = "test"
    needs_wall_clock = False
    symbols = ["AAA"]

    def __init__(self, events):
        self._events = events

    async def history(self):
        return []

    async def stream(self):
        for e in self._events:
            yield e

    async def close(self):
        pass


def test_runtime_pushes_ticks_bars_and_structure():
    ticks = [Tick("AAA", ts(0, 9, 15, s), 100 + s / 10, qty=10) for s in range(1, 50, 7)]
    runtime = Runtime(StaticFeed(ticks + [Heartbeat(ts(0, 9, 16, 5))]), ScannerConfig(timeframes=(1, 5)), 50)
    q = runtime.hub.register()
    asyncio.run(runtime.run())
    runtime.flush_dirty()
    messages = [json.loads(q.get_nowait()) for _ in range(q.qsize())]
    kinds = [m["type"] for m in messages]
    assert runtime.status == "ended"
    assert "bar" in kinds and "ticks" in kinds
    tick_msg = next(m for m in messages if m["type"] == "ticks")
    assert tick_msg["items"][0]["symbol"] == "AAA" and tick_msg["items"][0]["price"] == ticks[-1].price
    assert runtime.overview_message()["rows"][0]["price"] == ticks[-1].price


def test_exchange_clock_follows_tick_timestamps():
    runtime = Runtime(StaticFeed([]), ScannerConfig(), 50)
    runtime.process(Tick("AAA", int(time.time()) - 30, 100.0, qty=1))  # exchange 30s behind this PC
    assert abs(runtime.exchange_now() - (time.time() - 30)) < 2


def test_runtime_reports_feed_errors():
    class Broken(StaticFeed):
        async def history(self):
            raise RuntimeError("boom")

    runtime = Runtime(Broken([]), ScannerConfig(), 50)
    asyncio.run(runtime.run())
    assert runtime.status == "error" and "boom" in runtime.error
    assert runtime.meta()["error"] == runtime.error


def test_a_recorded_day_downloads_by_its_exact_name_only(tmp_path):
    from obscan.settings import SettingsStore

    chain = tmp_path / "chain"
    chain.mkdir()
    (chain / "nifty-chain-2026-12-29.csv").write_text("time,epoch\n09:05:00,1\n", encoding="utf-8")
    (tmp_path / "secret.csv").write_text("never", encoding="utf-8")
    app = create_app(store=SettingsStore(tmp_path / "settings.json"))
    with TestClient(app) as client:
        res = client.get("/api/chain/files/nifty-chain-2026-12-29.csv")
        assert res.status_code == 200 and res.text == "time,epoch\n09:05:00,1\n"
        assert res.headers["content-type"].startswith("text/csv")
        assert 'filename="nifty-chain-2026-12-29.csv"' in res.headers["content-disposition"]
        for bad in ("nifty-chain-2026-12-30.csv", "..%2Fsecret.csv", "settings.json", "%2E%2E%2Fsecret.csv"):
            assert client.get(f"/api/chain/files/{bad}").status_code == 404, bad
        assert client.get("/api/chain").json()["files"][0]["name"] == "nifty-chain-2026-12-29.csv"
