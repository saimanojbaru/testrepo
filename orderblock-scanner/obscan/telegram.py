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

from .board import board_text
from .calendar import calendar_text, today
from .chain import chain_text, chain_view
from .evidence import FITNESS
from .factors import checklist_text
from .flow import ACTIVE_DELTA, ACTIVE_RVOL
from .guide import grades_text, guide_text, start_text, with_plain, words_text
from .indices import canonical_index
from .journal import option_record_text, record_text
from .linkage import flip_map, flip_text
from .net import BrokerError, Http, UrllibHttp
from .newsdesk import news_text
from .options import NoPlan, option_inputs, option_text, price_inputs
from .priority import LEVELS, RANK, digest
from .profiles import PROFILE_KEYS, PROFILES, TESTED_EXIT_R
from .profiles import record_text as profile_record_text
from .review import review_text
from .sectors import is_index
from .strategydesk import strategies_text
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
TIER_MARK = {"critical": "‼️ ", "high": "❗ "}
PRIORITY_SHOWN = 10
FLOW_STOCKS_SHOWN = 8
BOARD_ROWS_SHOWN = 8
REVIEW_TRADES_SHOWN = 5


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


def _num(value: float | None, fmt: str, none: str = "-") -> str:
    return none if value is None else format(value, fmt)


def format_flow(msg: dict[str, Any], index: str = "NIFTY") -> str:
    """The Flow tab as one message: the index's move and who made it, where the traded value is, the
    volatility line and the risk strip. Description only, as on the tab."""
    lines = []
    d = msg["indices"].get(index)
    if d is not None:
        move = d["actual"] if d["actual"] is not None else d["points"]
        level = d["level"]
        pct = f" ({move / (level - move) * 100:+.2f}%)" if level and level - move else ""
        lines.append(f"{index} {move:+.1f} pts{pct} today")
        if d["top"]:
            names = ", ".join(f"{r['symbol']} {r['points']:+.1f}" for r in d["top"])
            lines.append(f"Top {len(d['top'])} {d['top_points']:+.1f} pts ({names}); the rest "
                         f"{d['rest_points']:+.1f} (est., all else unchanged)")
        value = ("traded value not in yet" if d["value_breadth"] is None
                 else f"{d['value_breadth'] * 100:.0f}% of traded value in rising stocks")
        lines.append(f"Breadth {d['up']} up / {d['down']} down · {value} · top 3 carry "
                     f"{d['concentration'] * 100:.0f}% of the points")
        if d["sectors"]:
            lines.append("Sectors, day / last hour / 15 min: " + " · ".join(
                f"{r['sector']} {r['day']:+.1f}/{r['hour']:+.1f}/{r['m15']:+.1f}" for r in d["sectors"][:5]))
        if d["coverage"] < COVERAGE_WARN:
            lines.append(f"Prices for {d['coverage'] * 100:.0f}% of the index weight so far.")
    stocks = msg["stocks"]
    if stocks:
        lines.append("Stocks by traded value: ₹ cr · relative volume · delta (est.) · from VWAP")
        for r in stocks[:FLOW_STOCKS_SHOWN]:
            rvol = "rvol -" if r["rvol"] is None else f"{r['rvol']:.1f}x"
            mark = " · ACTIVE" if r["active"] else ""
            lines.append(f"{r['symbol']} {_num(r['value_cr'], ',.0f')} · {rvol} · {_num(r['delta'], '+.2f')} · "
                         f"{_num(r['vwap_dist'], '+.2f')}%{mark}")
        active = [r["symbol"] for r in stocks if r["active"]]
        lines.append(f"Active (relative volume over {ACTIVE_RVOL:g}, |delta| over {ACTIVE_DELTA:g}): "
                     f"{', '.join(active) or 'none'}. {msg['active_test']}")
        if msg.get("rvol_test"):
            lines.append(f"Relative volume: {msg['rvol_test']}")
    v = msg["volatility"]
    when = "live" if v["live"] else f"close {v['as_of']}"
    rng = (f" · NIFTY range today {v['nifty_range']:.2f}% (median {v['nifty_median_range']:.2f}%)"
           if v["nifty_range"] is not None else "")
    lines.append(f"India VIX {v['vix']:.2f} ({when}): {v['state']}, percentile {v['pct']} of {v['sessions']} "
                 f"sessions{rng}")
    flagged = [i["text"] for i in msg["risk"] if i["warn"]]
    lines.append("Risk strip: " + (" · ".join(flagged) if flagged else "nothing flagged"))
    lines.append(msg["note"])
    return "\n".join(lines)


HELP = (
    f"{FITNESS}\n\n"
    "obscan commands:\n"
    "/guide - what each part of the app is for, in plain words\n"
    "/words [term] - what a word on the screens means (e.g. /words vwap)\n"
    "/status - feed and scanner state\n"
    "/picks - the indices, then the best stock setups with entry, stop and target\n"
    "/drivers [INDEX] [15m] - what is moving an index: points by stock and sector (default NIFTY, today)\n"
    "/near - symbols trading in or near a zone\n"
    "/zones SYMBOL - active zones for one symbol\n"
    "/flip [INDEX] [points] - how far each heavyweight would have to move to shift an index\n"
    "/option SYMBOL - a stock's plan in option terms: contract, spread, risk per lot, costs in R\n"
    "/chain [INDEX|SYMBOL] - option levels: open interest, walls, max pain, the straddle (levels, not a plan)\n"
    "/flow [INDEX] - where today's money is going and what moved the index (description, not a signal)\n"
    "/board - stocks in or near a zone, each with its option, after-costs verdict and enter-by and exit-by "
    "times (research, not a signal)\n"
    "/review - research: how finished plan trades did, by grade and against random entries, and the latest ones\n"
    "/news [SYMBOL] - the latest events from every source, each with its times and the sectors and stocks it may "
    "move (display only)\n"
    "/ideas - the trading ideas: today's results-day short and gap-down rebound buy, each with what to buy or sell, "
    "when to get in and out, its size and confidence grade, their paper trades after costs, the registered forward "
    "tally and the shadow bucket (paper only, no orders; /strategies and /signals do the same)\n"
    "/grades - what grade A, B and C mean, in plain words and rupees; /grades why - why A needs 13:00\n"
    "/priority - today's high and critical alerts\n"
    "/digest - alerts held back by the cooldown or the hourly cap\n"
    "/level [critical|high|medium|low] - which alerts reach this chat\n"
    "/profile [careful|tested|bold] - your risk profile: which plans it takes, its exit, caps and measured record\n"
    "/factors SYMBOL - every factor behind the stock's last grade-A plan: what decides it, context, not measured\n"
    "/record - how the app's plan alerts have actually done, by grade, and the forward test\n"
    "/events - today's expiries and events, and the events of the week ahead\n"
    "/mute [minutes] or /mute SYMBOL [minutes] - pause everything, or one symbol (default 60)\n"
    "/unmute - resume alerts"
)

# The first message: what the app is, in plain words, then where to go next. The commands stay on /help.
START = (f"{start_text()}\n\nSend /guide for what each part is for, /grades for what A, B and C mean, /words for the "
         "words, /help for every command.")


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
    practice = "[Practice] " if alert.get("practice") else ""
    if alert.get("kind") in ("digest", "strategy"):
        return f"{practice}{alert['title']}\n{alert['text']}"
    mark = TIER_MARK.get(str(alert.get("tier", "")), "")
    line = (f"{practice}{mark}{ARROW.get(alert.get('direction', ''), '•')} {alert['time']} "
            f"{alert['symbol']}: {alert['text']}")
    if not alert.get("plan"):
        return line
    plain = with_plain(alert).get("plain")
    word = GRADE_WORDS.get(alert.get("grade") or "")
    if plain and word:  # the grade in words, where a newcomer reads the plan
        plain = f"{plain} Grade {alert['grade']} is the {word} of three: a ranking, not a buy signal (/grades)."
    line = f"{line}\n{plain}" if plain else line
    text = f"{line}\n{alert['plan']}\n{alert['why']}" if alert.get("why") else f"{line}\n{alert['plan']}"
    verdict = alert.get("profile")
    extra = profile_line(verdict) if isinstance(verdict, dict) and alert.get("grade") == "A" else ""
    return f"{text}\n{extra}" if extra else text


GRADE_WORDS = {"A": "top", "B": "middle", "C": "lowest"}  # a plan alert's plain line ends with its grade in words


def profile_line(verdict: dict[str, Any]) -> str:
    """What the risk profile adds to a plan, or why it skips it; empty when it would repeat the plan (Tested)."""
    if not verdict.get("takes"):
        return f"{verdict['label']} skips it: {verdict['reason']}" if verdict.get("gates") else ""
    ex, parts = verdict["exit"], []
    if ex["target_r"] != TESTED_EXIT_R or ex.get("break_even_at") is not None:
        move = f", stop to entry once {ex['break_even_at']:.2f} trades" if ex.get("break_even_at") is not None else ""
        parts.append(f"target {ex['target']:.2f} ({ex['target_r']:g}R){move}")
    if (verdict.get("risk") or {}).get("per_trade"):
        parts.append(f"risk Rs {verdict['risk']['per_trade']:,} a trade")
    if verdict.get("max_trades"):
        parts.append(f"trade {verdict['trades_today']} of {verdict['max_trades']} today")
    return f"{verdict['label']}: {'; '.join(parts)}" if parts else ""


def routed_to(alert: dict[str, Any], channel: str) -> bool:
    """True when that channel's priority router let the alert through."""
    return bool((alert.get("route") or {}).get(channel, {}).get("send"))


class Deferred:
    """A reply built in a worker thread, off the engine's loop: it needs the network, or reads files."""

    failure = "Option quotes unavailable"
    errors: tuple[type[Exception], ...] = (BrokerError,)

    def __init__(self, work: Callable[[], str]) -> None:
        self.work = work

    async def answer(self) -> str:
        try:
            return await asyncio.to_thread(self.work)
        except self.errors as exc:
            return f"{self.failure}: {exc}"


class OptionRequest(Deferred):
    """/option for a stock: its plan priced in option terms."""

    def __init__(self, rt: Runtime, inputs: dict[str, Any]) -> None:
        assert rt.options is not None
        desk = rt.options
        super().__init__(lambda: option_text(price_inputs(desk, inputs, set(rt.scanner.symbols),
                                                          rt.risk_per_trade, rt.max_spread_pct)))


class ChainRequest(Deferred):
    """/chain (and /option for an index): the option levels, no plan."""

    def __init__(self, rt: Runtime, symbol: str, spot: float) -> None:
        assert rt.options is not None
        desk = rt.options
        super().__init__(lambda: chain_text(chain_view(desk, symbol, spot, set(rt.scanner.symbols),
                                                       rt.oi_baseline, rt.max_spread_pct)))


class ReviewRequest(Deferred):
    """/review: the Research tab as text. Past days come from the journal's trade index, read off the loop."""

    failure = "Research unavailable"
    errors = (OSError, ValueError)

    def __init__(self, rt: Runtime) -> None:
        work = rt.review_work(limit=REVIEW_TRADES_SHOWN)
        super().__init__(lambda: review_text(work(), REVIEW_TRADES_SHOWN, MAX_MESSAGE))


class TelegramBot:
    def __init__(
        self,
        client: TelegramClient,
        chat_id: str,
        runtime: Callable[[], Runtime | None],
        clock: Callable[[], float] = time.time,
        news: Callable[[], dict[str, Any]] | None = None,
        strategies: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.client = client
        self.chat_id = str(chat_id).strip()
        self._runtime = runtime
        self._news = news
        self._strategies = strategies
        self._clock = clock
        self._pending: list[dict[str, Any]] = []
        self._offset = 0
        self.muted_until = 0.0
        self.last_error: str | None = None

    # ----- alerts ----------------------------------------------------------------------------
    def on_alert(self, alert: dict[str, Any]) -> None:
        if self._clock() < self.muted_until or not routed_to(alert, "telegram"):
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
    def handle_update(self, update: dict[str, Any]) -> str | Deferred | None:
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
        if command == "/option":
            return self._option(args)
        if command == "/chain":
            return self._chain(args)
        if command == "/review":
            return self._review(args)
        handlers: dict[str, Callable[[list[str]], str]] = {
            "/start": lambda _a: START, "/help": lambda _a: HELP, "/guide": lambda _a: guide_text(),
            "/grades": lambda a: grades_text(a[0] if a else None),
            "/words": lambda a: words_text(" ".join(a)), "/status": self._status, "/picks": self._picks,
            "/near": self._near, "/drivers": self._drivers,
            "/zones": self._zones, "/mute": self._mute, "/unmute": self._unmute, "/flip": self._flip,
            "/priority": self._priority, "/digest": self._digest, "/level": self._level, "/record": self._record,
            "/events": self._events, "/flow": self._flow, "/board": self._board, "/profile": self._profile,
            "/factors": self._factors, "/news": self._news_cmd, "/strategies": self._strategies_cmd,
            "/signals": self._strategies_cmd, "/ideas": self._strategies_cmd,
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
        router = rt.routers.get("telegram")
        if router is not None:
            lines.append(f"Alerts: {router.prefs.level} and up")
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

    def _mute(self, args: list[str]) -> str:
        if args and not args[0].isdigit():
            return self._mute_symbol(args[0].upper(), args[1:])
        minutes = int(args[0]) if args and args[0].isdigit() else DEFAULT_MUTE_MIN
        self.muted_until = self._clock() + minutes * 60
        self._pending.clear()
        return f"Muted for {minutes} min."

    def _mute_symbol(self, symbol: str, args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        minutes = int(args[0]) if args and args[0].isdigit() else DEFAULT_MUTE_MIN
        until = int(rt.exchange_now()) + minutes * 60
        for router in rt.routers.values():
            router.snooze(symbol, until)
        return f"{symbol} snoozed for {minutes} min on every channel (Settings can mute it for good)."

    def _unmute(self, _args: list[str]) -> str:
        self.muted_until = 0.0
        rt = self._runtime()
        for router in (rt.routers.values() if rt else []):
            router.snoozed.clear()
        return "Alerts resumed."

    def _level(self, args: list[str]) -> str:
        rt = self._runtime()
        router = rt.routers.get("telegram") if rt else None
        if router is None:
            return "Starting..."
        if not args or args[0].lower() not in RANK:
            return f"Usage: /level {'|'.join(reversed(LEVELS))}. Now {router.prefs.level}."
        router.set_level(args[0].lower())
        return (f"This chat now gets {router.prefs.level} alerts and up "
                "(until the app restarts; set it in Settings to keep it).")

    def _profile(self, args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        if args:
            key = args[0].lower()
            if key not in PROFILE_KEYS:
                return f"Usage: /profile {'|'.join(PROFILE_KEYS)}. Now {rt.desk.profile.key}."
            rt.set_profile(key, rt.desk.risk_per_trade)
            now = rt.desk.status()
            return (f"Profile now {PROFILES[key].label}: today {now['trades_today']} taken, "
                    f"closed {now['closed_r']:+.1f}R. Switching back and forth never resets a profile's day. "
                    "Until the app restarts; set it in Settings to keep it.")
        now = rt.desk.status()
        lines = [f"Profile: {now['label']}. Today: {now['trades_today']} taken, closed {now['closed_r']:+.1f}R."]
        for p in PROFILES.values():
            lines.append(f"\n{p.label}: {p.blurb}\n{profile_record_text(p.key, rt.instrument)}")
        lines.append("\nA profile changes how often you trade and how a bad day looks, not the edge. "
                     "The forward test scores every grade-A plan at 2R whatever the profile.")
        return "\n".join(lines)

    def _factors(self, args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        if not args:
            return "Usage: /factors SYMBOL"
        symbol = canonical_index(args[0]) or args[0].upper()
        plans = [a for a in rt.alerts if a.get("symbol") == symbol and a.get("checklist")]
        if not plans:
            return f"No grade-A plan on {symbol} yet this session."
        last = plans[-1]
        return f"{symbol} {last.get('time', '')}, grade A:\n{checklist_text(last['checklist'])}"

    def _priority(self, _args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        top = [a for a in rt.alerts if RANK.get(str(a.get("tier", "low")), 0) >= RANK["high"]]
        if not top:
            return "No high or critical alert yet today."
        return "\n".join(format_alert(a) for a in top[-PRIORITY_SHOWN:])

    def _digest(self, _args: list[str]) -> str:
        rt = self._runtime()
        router = rt.routers.get("telegram") if rt else None
        if router is None:
            return "Starting..."
        return digest(router.take_held())

    def _events(self, _args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        return calendar_text(today(rt.exchange_now(), rt.events))

    def _record(self, _args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        rec = rt.record()
        parts = [record_text(rec["record"], rec["practice"])]
        if rec["open"]:
            parts.append(f"Still open: {rec['open']}")
        parts.append(option_record_text(rec["options"], rec["practice_options"]))
        parts.append(rec["protocol"]["text"])
        return "\n".join(parts)

    def _option(self, args: list[str]) -> str | Deferred:
        rt = self._runtime()
        if rt is None or rt.options is None:
            return "Starting..."
        if not args:
            return "Usage: /option SYMBOL"
        name = args[0].upper()
        symbol = canonical_index(name) or name
        engine = rt.scanner.engines.get(symbol)
        if engine is None:
            return f"{symbol} is not on the watchlist."
        if is_index(symbol):
            return self._chain([symbol])  # an index has levels, not a plan (F-76)
        try:
            inputs = option_inputs(engine)
        except NoPlan as exc:
            return str(exc)
        return OptionRequest(rt, inputs)

    def _chain(self, args: list[str]) -> str | Deferred:
        rt = self._runtime()
        if rt is None or rt.options is None:
            return "Starting..."
        name = " ".join(args).upper() if args else "NIFTY"
        symbol = canonical_index(name) or name
        engine = rt.scanner.engines.get(symbol)
        if engine is None:
            return f"{symbol} is not on the watchlist. Usage: /chain [INDEX|SYMBOL]"
        if engine.last_price is None:
            return f"No price for {symbol} yet."
        return ChainRequest(rt, symbol, engine.last_price)

    def _flow(self, args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        msg = rt.flow_message()
        index = canonical_index(" ".join(args)) if args else "NIFTY"
        if args and index is None:
            return f"Usage: /flow [{' | '.join(msg['indices']) or 'NIFTY'}]"
        return format_flow(msg, index or "NIFTY")

    def _news_cmd(self, args: list[str]) -> str:
        if self._news is None:
            return "News is not available here."
        symbol = args[0].upper() if args else None
        return news_text(self._news(), canonical_index(symbol) or symbol if symbol else None)

    def _strategies_cmd(self, _args: list[str]) -> str:
        if self._strategies is None:
            return "The Trading ideas tab is not available here."
        return strategies_text(self._strategies(), MAX_MESSAGE)

    def _board(self, _args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        return board_text(rt.board_message(), BOARD_ROWS_SHOWN, MAX_MESSAGE)

    def _review(self, _args: list[str]) -> str | Deferred:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        return ReviewRequest(rt)

    def _flip(self, args: list[str]) -> str:
        rt = self._runtime()
        if rt is None:
            return "Starting..."
        points = next((float(a) for a in args if a.replace(".", "", 1).isdigit()), None)
        names = [a for a in args if not a.replace(".", "", 1).isdigit()]
        index = canonical_index(" ".join(names)) if names else "NIFTY"
        fm = flip_map(index, rt.prices, rt.refresh_setups(), points) if index else None
        if fm is None:
            return "Usage: /flip [NIFTY|BANKNIFTY|SENSEX|...] [points]. Needs live index prices."
        return flip_text(fm)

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
                reply = await self._reply(update)
                if reply:
                    await self._send(reply)

    async def _reply(self, update: dict[str, Any]) -> str | None:
        """One command's answer. A command that fails is logged and answered, and the bot goes on to the next."""
        try:
            reply = self.handle_update(update)
            return await reply.answer() if isinstance(reply, Deferred) else reply
        except Exception:
            log.exception("telegram command failed")
            return "That command failed. The details are in the app's log."
