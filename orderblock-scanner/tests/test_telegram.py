import asyncio
import json

import pytest

from obscan.calendar import parse_events
from obscan.config import ScannerConfig
from obscan.feeds.simulator import SimulatedFeed
from obscan.net import BrokerError
from obscan.priority import NotifyPrefs, Router
from obscan.runtime import IdleFeed, Runtime
from obscan.telegram import (
    HELP,
    MAX_MESSAGE,
    ReviewRequest,
    TelegramBot,
    TelegramClient,
    detect_chats,
    format_alert,
    routed_to,
)
from obscan.timeutil import day_start_utc
from tests.fakes import FakeHttp

TOKEN = "123456789:AAH" + "x" * 32
CHAT = "4242"


def make_runtime():
    feed = SimulatedFeed(symbols=["AAA", "BBB"], seed=3, warmup_days=0)
    runtime = Runtime(IdleFeed(["AAA", "BBB"]), ScannerConfig(), 60,
                      routers={"telegram": Router(NotifyPrefs("low", max_per_hour=120))})
    for bar in feed.bars(3):
        runtime.process(bar)
    return runtime


def message(text, chat=CHAT, update_id=1):
    return {"update_id": update_id, "message": {"chat": {"id": int(chat), "first_name": "Me"}, "text": text}}


def alert(kind="zone_touched", score=70, severity="high", direction="bull", send=True, tier="high"):
    return {"ts": 0, "time": "10:00", "symbol": "AAA", "tf": 5, "kind": kind, "direction": direction,
            "severity": severity, "text": "Price in fresh 5m demand 1-2 (strong zone)", "score": score,
            "tier": tier, "route": {"telegram": {"send": send, "reason": "test"}}}


def make_bot(runtime=None, now=1000.0):
    clock = {"now": now}
    client = TelegramClient(TOKEN, FakeHttp())
    bot = TelegramBot(client, CHAT, lambda: runtime, clock=lambda: clock["now"])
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


def test_alert_routing_and_format():
    assert routed_to(alert(), "telegram") and not routed_to(alert(send=False), "telegram")
    assert not routed_to(alert(), "phone") and not routed_to({"kind": "BOS"}, "telegram")
    assert format_alert(alert()).startswith("❗ ▲ 10:00 AAA: Price in fresh")
    assert format_alert(alert(tier="low")).startswith("▲ 10:00 AAA")
    assert format_alert({**alert(tier="critical"), "practice": True}).startswith("[Practice] ‼️ ▲")


def test_batching_mute_and_truncation():
    bot, clock = make_bot()
    assert bot.take_batch() is None
    bot.on_alert(alert())
    bot.on_alert(alert(send=False))  # the router held it back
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
    start = bot.handle_update(message("/start@my_bot"))
    assert start.startswith("Stock-zone context with a negative option expectancy, estimated")
    assert "obscan commands:" in start
    status = bot.handle_update(message("/status"))
    assert "Feed: idle" in status and "Symbols: 2" in status
    zones = bot.handle_update(message("/zones aaa"))
    assert zones.startswith("AAA ") and ("score" in zones or "no active zones" in zones)
    assert bot.handle_update(message("/zones")) == "Usage: /zones SYMBOL"
    assert "not on the watchlist" in bot.handle_update(message("/zones ZZZ"))
    near = bot.handle_update(message("/near"))
    assert near.startswith(("AAA", "BBB", "No symbol"))
    assert "Alerts: low and up" in status
    assert bot.handle_update(message("/level critical")).startswith("This chat now gets critical alerts")
    assert runtime.routers["telegram"].prefs.level == "critical"
    assert "Usage: /level" in bot.handle_update(message("/level loud"))
    assert bot.handle_update(message("/priority")).startswith(("No high", "❗", "‼️", "▲", "▼"))
    assert bot.handle_update(message("/digest")).startswith(("Nothing was held back", "Held back"))
    assert "plan alert" in bot.handle_update(message("/record"))
    assert "Forward test (registered 2026-12-13)" in bot.handle_update(message("/record"))
    runtime.events = parse_events(["2026-12-29 TCS results"])
    runtime.exchange_now = lambda: day_start_utc(20816) + 10 * 3600  # 29 Dec 2026, 10:00 IST
    events = bot.handle_update(message("/events"))
    assert "Expiring today: NIFTY, BANKNIFTY" in events and "Event: TCS results" in events
    assert "snoozed for 30 min" in bot.handle_update(message("/mute AAA 30"))
    assert runtime.routers["telegram"].snoozed["AAA"] > 0
    assert bot.handle_update(message("/unmute")) == "Alerts resumed." and not runtime.routers["telegram"].snoozed
    assert "Usage: /flip" in bot.handle_update(message("/flip"))  # no index prices in this feed
    assert bot.handle_update(message("/frobnicate")).startswith("Unknown command /frobnicate")
    assert bot.handle_update(message("hello")) is None
    assert bot.handle_update(message("/status", chat="999")) is None  # strangers are ignored
    runtime.error = "token expired"
    assert "Problem: token expired" in bot.handle_update(message("/status"))


def test_commands_while_starting():
    bot, _ = make_bot(None)
    for cmd in ("/status", "/near", "/zones AAA", "/level high", "/priority", "/digest", "/record",
                "/flip", "/mute AAA", "/events", "/board", "/review"):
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
    bot = TelegramBot(TelegramClient(TOKEN, http), CHAT, lambda: None)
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
    assert any("obscan commands:" in t for t in sent) and any("AAA" in t for t in sent)
    assert bot.last_error == "network down"


def test_board_and_review_commands():
    runtime = make_runtime()
    bot, _clock = make_bot(runtime)
    board = bot.handle_update(message("/board"))
    assert board.startswith("Board ") and board.endswith("Not a tested signal. Paper only. See evidence screen.")
    assert len(board) <= MAX_MESSAGE
    reply = bot.handle_update(message("/review"))
    assert isinstance(reply, ReviewRequest)
    text = asyncio.run(reply.answer())
    assert text.startswith("This tab is for research. The forward test is running.") and len(text) <= MAX_MESSAGE
    assert "/board - " in HELP and "/review - " in HELP


def test_review_answers_when_the_journal_cannot_be_read():
    runtime = make_runtime()

    class BrokenIndex:
        def trades(self, _before_day):
            raise OSError("disk gone")

    runtime.trade_index = BrokenIndex()
    bot, _clock = make_bot(runtime)
    assert asyncio.run(bot.handle_update(message("/review")).answer()) == "Research unavailable: disk gone"


def test_a_failing_command_is_answered_and_the_bot_goes_on(monkeypatch, caplog):
    runtime = make_runtime()
    bot, _clock = make_bot(runtime)

    def broken():
        raise KeyError("rows")

    monkeypatch.setattr(runtime, "board_message", broken)
    assert asyncio.run(bot._reply(message("/board"))) == "That command failed. The details are in the app's log."
    assert "telegram command failed" in caplog.text
    assert "obscan commands:" in asyncio.run(bot._reply(message("/help", update_id=2)))
