import asyncio
import json

import pytest

from obscan.config import ScannerConfig
from obscan.feeds.simulator import SimulatedFeed
from obscan.net import BrokerError
from obscan.runtime import IdleFeed, Runtime
from obscan.telegram import MAX_MESSAGE, TelegramBot, TelegramClient, detect_chats, format_alert, wanted
from tests.fakes import FakeHttp

TOKEN = "123456789:AAH" + "x" * 32
CHAT = "4242"


def make_runtime():
    feed = SimulatedFeed(symbols=["AAA", "BBB"], seed=3, warmup_days=0)
    runtime = Runtime(IdleFeed(["AAA", "BBB"]), ScannerConfig(), 60)
    for bar in feed.bars(3):
        runtime.process(bar)
    return runtime


def message(text, chat=CHAT, update_id=1):
    return {"update_id": update_id, "message": {"chat": {"id": int(chat), "first_name": "Me"}, "text": text}}


def alert(kind="zone_touched", score=70, severity="high", direction="bull"):
    return {"ts": 0, "time": "10:00", "symbol": "AAA", "tf": 5, "kind": kind, "direction": direction,
            "severity": severity, "text": "Price in fresh 5m demand 1-2 - score 70", "score": score}


def make_bot(runtime=None, now=1000.0):
    clock = {"now": now}
    client = TelegramClient(TOKEN, FakeHttp())
    bot = TelegramBot(client, CHAT, 60, lambda: runtime, clock=lambda: clock["now"])
    return bot, clock


def test_client_validates_and_redacts_token():
    with pytest.raises(ValueError, match="BotFather"):
        TelegramClient("not-a-token")
    http = FakeHttp({"/sendMessage": BrokerError(f"https://api.telegram.org/bot{TOKEN}/sendMessage -> HTTP 401")})
    client = TelegramClient(TOKEN, http)
    with pytest.raises(BrokerError) as info:
        client.send(CHAT, "hi")
    assert TOKEN not in str(info.value) and "<bot-token>" in str(info.value)
    with pytest.raises(BrokerError, match="chat not found"):
        TelegramClient(TOKEN, FakeHttp({"/sendMessage": {"ok": False, "description": "chat not found"}})).send(
            CHAT, "hi")


def test_client_send_and_detect():
    http = FakeHttp({"/sendMessage": {"ok": True, "result": {}},
                     "/getUpdates": {"ok": True, "result": [message("/start"), message("hi", chat="77"),
                                                            {"update_id": 9}]}})
    client = TelegramClient(TOKEN, http)
    client.send(CHAT, "x" * 5000)
    form = http.calls[0][2]
    assert form["chat_id"] == CHAT and len(form["text"]) == MAX_MESSAGE and form["disable_web_page_preview"] == "true"
    assert detect_chats(client) == [{"chat_id": CHAT, "name": "Me"}, {"chat_id": "77", "name": "Me"}]
    assert json.loads(http.calls[-1][2]["allowed_updates"]) == ["message"]


def test_alert_filter_and_format():
    assert wanted(alert(), 60) and not wanted(alert(score=50), 60)
    assert wanted(alert("sweep", severity="high"), 60) and not wanted(alert("sweep", severity="info"), 60)
    assert wanted(alert("breakout"), 60) and not wanted(alert("BOS"), 60)
    assert format_alert(alert()).startswith("▲ 10:00 AAA: Price in fresh")


def test_batching_mute_and_truncation():
    bot, clock = make_bot()
    assert bot.take_batch() is None
    bot.on_alert(alert())
    bot.on_alert(alert(score=10))  # below the bar
    assert bot.take_batch().count("\n") == 0
    assert bot.handle_update(message("/mute 5")) == "Muted for 5 min."
    bot.on_alert(alert())
    assert bot.take_batch() is None
    clock["now"] += 301
    for _ in range(200):
        bot.on_alert(alert())
    text = bot.take_batch()
    assert len(text) <= MAX_MESSAGE and text.endswith("(200 alerts)")
    assert bot.handle_update(message("/unmute")) == "Alerts resumed."


def test_commands():
    runtime = make_runtime()
    bot, _clock = make_bot(runtime)
    assert "/zones SYMBOL" in bot.handle_update(message("/help"))
    assert bot.handle_update(message("/start@my_bot")).startswith("obscan commands")
    status = bot.handle_update(message("/status"))
    assert "Feed: idle" in status and "Symbols: 2" in status
    zones = bot.handle_update(message("/zones aaa"))
    assert zones.startswith("AAA ") and ("score" in zones or "no active zones" in zones)
    assert bot.handle_update(message("/zones")) == "Usage: /zones SYMBOL"
    assert "not on the watchlist" in bot.handle_update(message("/zones ZZZ"))
    near = bot.handle_update(message("/near"))
    assert near.startswith(("AAA", "BBB", "No symbol"))
    assert bot.handle_update(message("/score 75")).startswith("Alerting on zones scoring 75+")
    assert bot.min_score == 75
    assert "Usage" in bot.handle_update(message("/score lots"))
    assert bot.handle_update(message("/frobnicate")).startswith("Unknown command /frobnicate")
    assert bot.handle_update(message("hello")) is None
    assert bot.handle_update(message("/status", chat="999")) is None  # strangers are ignored
    runtime.error = "token expired"
    assert "Problem: token expired" in bot.handle_update(message("/status"))


def test_commands_while_starting():
    bot, _ = make_bot(None)
    for cmd in ("/status", "/near", "/zones AAA"):
        assert bot.handle_update(message(cmd)) == "Starting..."


def test_bot_loops_send_batches_and_replies(monkeypatch):
    monkeypatch.setattr("obscan.telegram.BATCH_SEC", 0.01)
    updates = [[message("/help", update_id=5)], []]

    def get_updates(_url, data):
        assert int(data["offset"]) in (0, 6)
        if not updates:
            raise BrokerError("network down")
        return {"ok": True, "result": updates.pop(0)}

    http = FakeHttp({"/getUpdates": get_updates, "/sendMessage": {"ok": True, "result": {}}})
    bot = TelegramBot(TelegramClient(TOKEN, http), CHAT, 60, lambda: None)
    bot.on_alert(alert())

    async def run():
        task = asyncio.create_task(bot.run())
        for _ in range(200):
            await asyncio.sleep(0.01)
            sent = [c[2]["text"] for c in http.calls if "sendMessage" in c[1]]
            if len(sent) >= 2 and bot.last_error:
                break
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return sent

    sent = asyncio.run(run())
    assert any(t.startswith("obscan commands") for t in sent) and any("AAA" in t for t in sent)
    assert bot.last_error == "network down"
