"""Telegram bot: pushes zone alerts to one chat and answers a few commands.

Setup: create a bot with @BotFather (gives the token), send it /start from your phone, then
use "Detect chat" in the app (or ``obscan telegram-detect``) to fill in your chat id. The bot
only ever talks to that one chat; messages from anyone else are ignored.

It uses long polling (no public URL or webhook needed), so it runs on the phone itself, in
Termux, or on any always-on machine.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .indices import canonical_index
from .net import BrokerError, Http, UrllibHttp
from .sectors import is_index
from .timeutil import fmt_ist

if TYPE_CHECKING:
    from .runtime import Runtime

log = logging.getLogger(__name__)
API = "https://api.telegram.org"
TOKEN_PATTERN = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")
POLL_TIMEOUT_SEC = 20
BATCH_SEC = 3.0  # gather alerts that land together into one message
MAX_MESSAGE = 3800  # Telegram's limit is 4096 characters
MAX_BACKOFF_SEC = 60.0
DEFAULT_MUTE_MIN = 60
ZONES_SHOWN = 6
COVERAGE_WARN = 0.9
ARROW = {"bull": "▲", "bear": "▼"}


def _index_line(indices: list[dict[str, Any]]) -> str:
    """``NIFTY 26,012.40 +0.41% ▲ · SENSEX ...``: price, day change, structure direction."""
    parts = []
    for t in indices:
        if t["price"] is None:
            continue
        chg = f" {t['chg']:+.2f}%" if t["chg"] is not None else ""
        parts.append(f"{t['symbol']} {t['price']:,.2f}{chg} {ARROW.get(t['setup']['bias'], '•')}")
    return " · ".join(parts)

def format_drivers(index: str, d: dict[str, Any], level: float | None) -> str:
    """One index's drivers as a short message: points, breadth, sectors, top members."""
    window = "today" if d["window"] == "day" else "last 15 min"
    move = d["actual"] if d["actual"] is not None else d["points"]
    pct = f" ({move / (level - move) * 100:+.2f}%)" if level and level - move else ""
    lines = [f"{index} {move:+.1f} pts{pct} · {window}"]
    weight = d["up_weight"] * 100
    push = "pulling it down" if d["points"] < 0 else "lifting it"
    lines.append(f"Breadth {d['up']} up / {d['down']} down · {weight:.0f}% of weight rising · "
                 f"top 3 carry {d['concentration'] * 100:.0f}% of the points {push}")
    if d["sectors"]:
        lines.append("Sectors: " + " · ".join(f"{s['sector']} {s['points']:+.1f}" for s in d["sectors"][:6]))
    for label, rows in (("Adding", d["adding"]), ("Dragging", d["dragging"])):
        if rows:
            lines.append(f"{label}: " + " · ".join(f"{r['symbol']} {r['points']:+.1f}" for r in rows))
    if d["coverage"] < COVERAGE_WARN:
        lines.append(f"Prices for {d['coverage'] * 100:.0f}% of the index weight so far.")
    return "\n".join(lines)


HELP = (
    "obscan commands:\n"
    "/status - feed and scanner state\n"
    "/picks - the indices, then the best stock setups with entry, stop and target\n"
    "/drivers [INDEX] [15m] - what is moving an index: points by stock and sector (default NIFTY, today)\n"
    "/near - symbols trading in or near a zone\n"
    "/zones SYMBOL - active zones for one symbol\n"
    "/score N - only alert on zones scoring N or more\n"
    "/mute [minutes] - pause alerts (default 60)\n"
    "/unmute - resume alerts"
)


class TelegramClient:
    def __init__(self, token: str, http: Http | None = None) -> None:
        token = token.strip()
        if not TOKEN_PATTERN.match(token):
            raise ValueError("that does not look like a bot token (expected 123456789:AA...) - copy it from @BotFather")
        self._token = token
        self._http = http or UrllibHttp(timeout=POLL_TIMEOUT_SEC + 15)

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        url = f"{API}/bot{self._token}/{method}"
        form = {k: v if isinstance(v, str) else json.dumps(v) for k, v in (params or {}).items()}
        try:
            raw = self._http.post(url, form)
        except BrokerError as exc:  # the token is part of the URL; never let it reach logs or the UI
            raise BrokerError(str(exc).replace(self._token, "<bot-token>")) from None
        payload = json.loads(raw)
        if not payload.get("ok"):
            raise BrokerError(f"Telegram {method}: {payload.get('description', 'error')}")
        return payload["result"]

    def send(self, chat_id: str, text: str) -> None:
        self.call("sendMessage", {"chat_id": chat_id, "text": text[:MAX_MESSAGE], "disable_web_page_preview": True})

    def updates(self, offset: int, timeout: int = POLL_TIMEOUT_SEC) -> list[dict[str, Any]]:
        return self.call("getUpdates", {"offset": offset, "timeout": timeout, "allowed_updates": ["message"]})


def detect_chats(client: TelegramClient) -> list[dict[str, str]]:
    """Chats that recently messaged the bot, so the user can pick theirs."""
    seen: dict[str, dict[str, str]] = {}
    for update in client.updates(0, timeout=0):
        chat = (update.get("message") or {}).get("chat") or {}
        if "id" in chat:
            name = chat.get("title") or " ".join(filter(None, [chat.get("first_name"), chat.get("last_name")]))
            seen[str(chat["id"])] = {"chat_id": str(chat["id"]), "name": name or chat.get("username", "")}
    return list(seen.values())


def format_alert(alert: dict[str, Any]) -> str:
    line = f"{ARROW.get(alert.get('direction', ''), '•')} {alert['time']} {alert['symbol']}: {alert['text']}"
    return f"{line}\n{alert['plan']}" if alert.get("plan") else line


def wanted(alert: dict[str, Any], min_score: int) -> bool:
    """Phone-worthy alerts only: zone events above the score bar, major sweeps, PDH/PDL breaks."""
    kind = alert.get("kind", "")
    if kind.startswith("zone_"):
        # Zone trades lost money on indices in the backtest, so an index zone never buzzes the phone.
        return not is_index(str(alert.get("symbol", ""))) and int(alert.get("score", 0)) >= min_score
    if kind == "sweep":
        return alert.get("severity") == "high"
    return kind == "breakout"


class TelegramBot:
    def __init__(
        self,
        client: TelegramClient,
        chat_id: str,
        min_score: int,
        runtime: Callable[[], Runtime | None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self.chat_id = str(chat_id).strip()
        self.min_score = min_score
        self._runtime = runtime
        self._clock = clock
        self._pending: list[dict[str, Any]] = []
        self._offset = 0
        self.muted_until = 0.0
        self.last_error: str | None = None

    # ----- alerts ----------------------------------------------------------------------------
    def on_alert(self, alert: dict[str, Any]) -> None:
        if self._clock() < self.muted_until or not wanted(alert, self.min_score):
            return
        self._pending.append(alert)

    def take_batch(self) -> str | None:
        if not self._pending:
            return None
        batch, self._pending = self._pending, []
        lines = [format_alert(a) for a in batch]
        text = "\n".join(lines)
        if len(text) > MAX_MESSAGE:
            text = text[:MAX_MESSAGE - 40].rsplit("\n", 1)[0] + f"\n... and more ({len(lines)} alerts)"
        return text

    # ----- commands --------------------------------------------------------------------------
    def handle_update(self, update: dict[str, Any]) -> str | None:
        message = update.get("message") or {}
        chat = str((message.get("chat") or {}).get("id", ""))
        text = (message.get("text") or "").strip()
        if not text.startswith("/"):
            return None
        if chat != self.chat_id:
            log.warning("telegram: ignoring a message from an unknown chat")
            return None
        command, *args = text.split()
        command = command.split("@", 1)[0].lower()
        handlers: dict[str, Callable[[list[str]], str]] = {
            "/start": lambda _a: HELP, "/help": lambda _a: HELP, "/status": self._status, "/picks": self._picks,
            "/near": self._near, "/drivers": self._drivers,
            "/zones": self._zones, "/score": self._score, "/mute": self._mute, "/unmute": self._unmute,
        }
        handler = handlers.get(command)
        return handler(args) if handler else f"Unknown command {command}.\n\n{HELP}"

    def _status(self, _args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        lines = [f"Feed: {rt.feed.name} - {rt.status}", f"Symbols: {len(rt.scanner.symbols)}"]
        for problem in (rt.error, rt.feed_error):
            if problem:
                lines.append(f"Problem: {problem}")
        lines.append(f"Alert score: {self.min_score}+")
        if self._clock() < self.muted_until:
            lines.append(f"Muted until {fmt_ist(int(self.muted_until))}")
        return "\n".join(lines)

    def _picks(self, _args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        pulse = rt.pulse_message()
        tiles = {t["symbol"]: t for t in pulse["tiles"]}
        b = pulse["breadth"]
        lines = [_index_line(pulse["indices"])] if pulse["indices"] else []
        lines.append(f"Breadth {b['up']} up / {b['down']} down of {b['n']}")
        head = len(lines)
        for symbol in pulse["picks"]:
            t = tiles[symbol]
            s = t["setup"]
            lines.append(f"{ARROW.get(s['bias'], '•')} {symbol} {t['price']:.2f} grade {s['grade']}: {s['action']}")
        if len(lines) == head:
            lines.append("No graded setup is in or near its zone right now.")
        return "\n".join(lines)

    def _drivers(self, args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        window = "15m" if any(a.lower() in ("15m", "15", "now") for a in args) else "day"
        names = [a for a in args if a.lower() not in ("15m", "15", "now", "day", "today")]
        index = canonical_index(" ".join(names)) if names else "NIFTY"
        tiles = {t["symbol"]: t for t in rt.pulse_message()["indices"] if t.get("drivers")}
        if index not in tiles:
            return f"Usage: /drivers [{' | '.join(tiles) or 'NIFTY'}] [15m]"
        return format_drivers(index, tiles[index]["drivers"][window], tiles[index]["price"])

    def _near(self, _args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        lines = []
        for row in rt.overview_message()["rows"]:
            if not row["status"]:
                continue
            side = row["status"].split("_", 1)[1]
            zone = row[side]
            where = "IN" if row["status"].startswith("in_") else f"{zone['dist']:.2f}% from"
            lines.append(f"{row['symbol']} {row['price']:.2f} {where} {zone['tf']}m {side} "
                         f"{zone['bottom']:.2f}-{zone['top']:.2f} (score {zone['score']})")
        return "\n".join(lines) or "No symbol is in or near a zone right now."

    def _zones(self, args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        if not args:
            return "Usage: /zones SYMBOL"
        symbol = args[0].upper()
        engine = rt.scanner.engines.get(symbol)
        if engine is None:
            return f"{symbol} is not on the watchlist."
        price = engine.last_price
        zones = engine.zones.active()
        if price is not None:
            zones = sorted(zones, key=lambda z: abs(z.distance_pct(price)))
        lines = [f"{symbol} {price:.2f}" if price is not None else symbol]
        for z in zones[:ZONES_SHOWN]:
            side = "demand" if z.direction.value == "bull" else "supply"
            lines.append(f"{ARROW[z.direction.value]} {z.tf}m {side} {z.bottom:.2f}-{z.top:.2f} "
                         f"score {z.score} {z.state.value.lower()}")
        return "\n".join(lines) if len(lines) > 1 else f"{symbol}: no active zones."

    def _score(self, args: list[str]) -> str:
        if not args or not args[0].isdigit() or not 0 <= int(args[0]) <= 100:
            return f"Usage: /score N (0-100). Now {self.min_score}."
        self.min_score = int(args[0])
        return f"Alerting on zones scoring {self.min_score}+ (until the app restarts; set it in Settings to keep it)."

    def _mute(self, args: list[str]) -> str:
        minutes = int(args[0]) if args and args[0].isdigit() else DEFAULT_MUTE_MIN
        self.muted_until = self._clock() + minutes * 60
        self._pending.clear()
        return f"Muted for {minutes} min."

    def _unmute(self, _args: list[str]) -> str:
        self.muted_until = 0.0
        return "Alerts resumed."

    # ----- loops -----------------------------------------------------------------------------
    async def run(self) -> None:
        await asyncio.gather(self._send_loop(), self._poll_loop())

    async def _send(self, text: str) -> None:
        try:
            await asyncio.to_thread(self.client.send, self.chat_id, text)
            self.last_error = None
        except (BrokerError, ValueError) as exc:
            self.last_error = str(exc)
            log.warning("telegram send failed: %s", exc)

    async def _send_loop(self) -> None:
        while True:
            await asyncio.sleep(BATCH_SEC)
            text = self.take_batch()
            if text:
                await self._send(text)

    async def _poll_loop(self) -> None:
        backoff = 1.0
        while True:
            try:
                updates = await asyncio.to_thread(self.client.updates, self._offset)
                backoff = 1.0
            except (BrokerError, ValueError) as exc:  # ValueError: a garbled (non-JSON) reply
                self.last_error = str(exc)
                log.warning("telegram poll failed: %s", exc)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_SEC)
                continue
            for update in updates:
                self._offset = max(self._offset, int(update.get("update_id", 0)) + 1)
                reply = self.handle_update(update)
                if reply:
                    await self._send(reply)
