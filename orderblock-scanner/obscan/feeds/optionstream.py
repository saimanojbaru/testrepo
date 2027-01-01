"""NIFTY option prices on a broker connection of their own (0.24.0), for the option-chain recorder and the shadow
bucket's paper fills. Market data only: nothing here places an order.

The stock feed is left as it was: its connection, what it subscribes and its code (``socket.py``, ``upstox.py``,
``kite.py``) do not change, and this connection never subscribes a stock. The stream stands in for the quote request
of ``OptionDesk.quotes(..., live=True)``, contract by contract, and only while it is live; otherwise that request runs
as before. It is live when all of these hold:

- it is 09:15 to 15:10 IST on a trading day, so nothing new runs beside the stock feed at the pre-open auction the
  registered ideas buy in or at the 15:14 close they sell at;
- the stock feed had been connected for a minute when the stream connected;
- frames keep coming (none for 5 s is silent) and are not late (more than 3 s behind the broker's clock);
- the broker has sent that contract since the stream connected.

It stops for the rest of the day when the stock feed drops while it runs, so a stock feed reconnecting never finds
the account's connections taken (an Upstox standard account has two: the stock feed's and this one); when the broker
refuses it or closes it within 10 s of opening (it is not asked again that day); and after its third connection of
the day, a Settings save's included. The switch is in Settings, Trading ideas."""

from __future__ import annotations

import json
import logging
import struct
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any, Protocol

from ..calendar import is_session
from ..options import Quote
from ..timeutil import ist_day, ist_seconds_of_day
from . import protowire as pw
from .kite import DEPTH_ENTRY, DEPTH_OFFSET, DEPTH_SIDE, SOCKET_URL, parse_packet, split_frame
from .socket import PING_INTERVAL_SEC, PING_TIMEOUT_SEC, WsFactory, default_ws_factory
from .upstox import FEED_URL, OPCODE_BINARY, subscribe_message

log = logging.getLogger(__name__)

SOURCE = "stream"            # Quote.src of a quote the stream priced (a request's is "request")
OPEN_MIN = 9 * 60 + 15       # after the pre-open auction (09:00-09:08) and the open
CLOSE_MIN = 15 * 60 + 10     # before the registered ideas' 15:14 close
STEADY_SEC = 60.0            # the stock feed connected this long before the stream connects
SILENT_SEC = 5.0             # no frame for this long: not live
LAG_SEC = 3.0                # frames this far behind the broker's clock: not live
QUICK_SEC = 10.0             # closed by the broker this soon after opening: taken as a refusal
MAX_CONNECTS = 3             # connections in a day, the first included
RETRY_SEC = (30.0, 60.0)     # the wait before the second and the third
MAX_KEYS = 300               # contracts subscribed in a day: the band follows NIFTY, so new strikes join
HALT_WAIT_SEC = 4.0          # how long a stop waits for the connection to close
# Kite's instrument tokens of the indices a snapshot asks with the options (an index's is its exchange token * 256 + 9,
# the NSE index segment): NIFTY, whose price centres the strikes, and Bank Nifty and India VIX, written beside it. The
# keys are ``indices``' Kite keys (a test holds them equal; this module stays off the rest of the app).
KITE_INDEX_TOKENS = {"NSE:NIFTY 50": 256265, "NSE:NIFTY BANK": 260105, "NSE:INDIA VIX": 264969}
KITE_FULL_BYTES = DEPTH_OFFSET + 2 * DEPTH_SIDE * DEPTH_ENTRY  # 184: a full-mode packet, with the book

# A decoded frame: the broker's time of it (seconds; None: it did not say), the quotes with their book, and those with
# the last trade alone (an index, or an update without the book: it refreshes the last price of the quote held).
Decoded = tuple[float | None, dict[str, Quote], dict[str, Quote]]


# ----- the brokers' frames ----------------------------------------------------------------------------------------
def upstox_quotes(frame: bytes) -> Decoded:
    """One FeedResponse (MarketDataFeed V3: 2 feeds, 3 currentTs in ms) and a quote for each instrument in it. Full
    mode: LTPC {1 ltp, 2 ltt ms}, MarketFullFeed {2 marketLevel {1 bidAskQuote[] {1 bidQ, 2 bidP, 3 askQ, 4 askP}},
    6 vtt, 7 oi}; an index sends its LTPC alone."""
    msg = pw.parse(frame)
    ms = pw.int64(msg, 3)
    full: dict[str, Quote] = {}
    partial: dict[str, Quote] = {}
    for raw in msg.get(2, []):
        if not isinstance(raw, bytes):
            continue
        entry = pw.parse(raw)
        key, feed = pw.string(entry, 1), pw.message(entry, 2)
        got = _upstox_quote(feed) if key and feed is not None else None
        if key and got is not None:
            (full if got[1] else partial)[key] = got[0]
    return (ms / 1000 if ms else None), full, partial


def _upstox_parts(feed: pw.Fields) -> tuple[pw.Fields | None, pw.Fields | None]:
    """(LTPC, MarketFullFeed) of a Feed: {1 ltpc | 2 fullFeed {1 marketFF {1 ltpc} | 2 indexFF {1 ltpc}}}."""
    full = pw.message(feed, 2)
    if full is None:
        return pw.message(feed, 1), None
    market = pw.message(full, 1)
    if market is not None:
        return pw.message(market, 1), market
    index = pw.message(full, 2)
    return (pw.message(index, 1) if index is not None else None), None


def _upstox_quote(feed: pw.Fields) -> tuple[Quote, bool] | None:
    """The quote of one Feed, and whether it carries the book (a MarketFullFeed)."""
    ltpc, market = _upstox_parts(feed)
    ltp = (pw.double(ltpc, 1) or 0.0) if ltpc is not None else 0.0
    ltt_ms = pw.int64(ltpc, 2) if ltpc is not None else None
    bid = ask = None
    bid_qty = ask_qty = bid_qty5 = ask_qty5 = oi = volume = 0.0
    if market is not None:
        level = pw.message(market, 2)
        book = [pw.parse(raw) for raw in (level.get(1, []) if level else [])[:5] if isinstance(raw, bytes)]
        if book:
            q = book[0]
            bid, ask = pw.double(q, 2) or None, pw.double(q, 4) or None
            bid_qty, ask_qty = float(pw.int64(q, 1) or 0), float(pw.int64(q, 3) or 0)
            bid_qty5 = sum(float(pw.int64(e, 1) or 0) for e in book)  # full mode sends five levels
            ask_qty5 = sum(float(pw.int64(e, 3) or 0) for e in book)
        oi, volume = pw.double(market, 7) or 0.0, float(pw.int64(market, 6) or 0)
    if not ltp and bid is None and ask is None:
        return None
    return Quote(ltp, bid, ask, oi, volume, int(ltt_ms // 1000) if ltt_ms else None, bid_qty=bid_qty,
                 ask_qty=ask_qty, src=SOURCE, bid_qty5=bid_qty5, ask_qty5=ask_qty5), market is not None


def _qty(packet: bytes, at: int) -> float:
    """The quantity of one Kite depth entry {quantity, price, orders} starting at byte ``at``."""
    return float(struct.unpack_from(">I", packet, at)[0])


def kite_quotes(frame: bytes, keys: dict[int, str]) -> Decoded:
    """One Kite frame (the newest exchange time in it; a heartbeat has none) and a quote for each packet of a contract
    in ``keys`` (by instrument token). Full mode: 184 bytes, the depth from byte 64 in 12-byte entries {quantity,
    price, orders}, five bids then five offers; an index packet (28 or 32 bytes) has the last price alone."""
    newest: float | None = None
    full: dict[str, Quote] = {}
    partial: dict[str, Quote] = {}
    for packet in split_frame(frame):
        raw = parse_packet(packet)
        if raw is None:
            continue
        if raw.get("ts"):
            newest = max(newest or 0.0, float(raw["ts"]))
        key = keys.get(raw["token"])
        if key is None:
            continue
        book = len(packet) == KITE_FULL_BYTES
        sell_at = DEPTH_OFFSET + DEPTH_SIDE * DEPTH_ENTRY
        bids = [_qty(packet, DEPTH_OFFSET + i * DEPTH_ENTRY) for i in range(DEPTH_SIDE)] if book else []
        asks = [_qty(packet, sell_at + i * DEPTH_ENTRY) for i in range(DEPTH_SIDE)] if book else []
        bid_qty, ask_qty = (bids[0] if bids else 0.0), (asks[0] if asks else 0.0)
        (full if book else partial)[key] = Quote(
            raw["ltp"], raw.get("bid") or None, raw.get("ask") or None, float(raw.get("oi") or 0),
            float(raw.get("volume") or 0), raw.get("last_trade_time") or None, bid_qty=bid_qty, ask_qty=ask_qty,
            src=SOURCE, bid_qty5=sum(bids), ask_qty5=sum(asks))
    return newest, full, partial


class Link(Protocol):
    broker: str

    def connect(self) -> tuple[str, dict[str, str]]: ...
    def subscribe(self, ws: Any, keys: list[str]) -> list[str]: ...
    def decode(self, frame: bytes) -> Decoded: ...
    def secrets(self) -> list[str]: ...


class UpstoxLink:
    broker = "upstox"

    def __init__(self, token: str) -> None:
        self._token = token

    def connect(self) -> tuple[str, dict[str, str]]:
        return FEED_URL, {"Authorization": f"Bearer {self._token}"}

    def subscribe(self, ws: Any, keys: list[str]) -> list[str]:
        if keys:
            ws.send(subscribe_message(keys, mode="full"), opcode=OPCODE_BINARY)
        return keys

    def decode(self, frame: bytes) -> Decoded:
        return upstox_quotes(frame)

    def secrets(self) -> list[str]:
        return [self._token]


class KiteLink:
    broker = "kite"

    def __init__(self, api_key: str, token: str, token_of: Callable[[str], int | None]) -> None:
        self._api_key, self._token, self._token_of = api_key, token, token_of
        self._keys: dict[int, str] = {}  # contract keys by instrument token, for the frames

    def connect(self) -> tuple[str, dict[str, str]]:
        query = urllib.parse.urlencode({"api_key": self._api_key, "access_token": self._token})
        return f"{SOCKET_URL}?{query}", {"X-Kite-Version": "3"}

    def subscribe(self, ws: Any, keys: list[str]) -> list[str]:
        """Subscribes the keys it knows a token for (a contract's comes from the day's list) and returns them."""
        tokens = {t: k for k in keys if (t := self._token_of(k) or KITE_INDEX_TOKENS.get(k))}
        if tokens:
            self._keys.update(tokens)
            ws.send(json.dumps({"a": "subscribe", "v": list(tokens)}))
            ws.send(json.dumps({"a": "mode", "v": ["full", list(tokens)]}))
        return list(tokens.values())

    def decode(self, frame: bytes) -> Decoded:
        return kite_quotes(frame, self._keys)

    def secrets(self) -> list[str]:
        return [self._api_key, self._token]


def link_for(broker: str, api_key: str, token: str, token_of: Callable[[str], int | None]) -> Link | None:
    """The stream's link for the broker the feed uses; None for the practice feeds, which have no stream."""
    if broker == "upstox" and token:
        return UpstoxLink(token)
    if broker == "kite" and api_key and token:
        return KiteLink(api_key, token, token_of)
    return None


def in_window(now: float) -> bool:
    sec = ist_seconds_of_day(int(now))
    return is_session(ist_day(int(now))) and OPEN_MIN * 60 <= sec < CLOSE_MIN * 60


def merged(held: dict[str, Quote], full: dict[str, Quote], partial: dict[str, Quote]) -> dict[str, Quote]:
    """The quotes to hold after a frame: its full quotes as they are, and each last-trade-only one as the last price
    (and time, and volume when it says) of the quote already held, its book kept."""
    out = dict(full)
    for key, p in partial.items():
        prev = out.get(key) or held.get(key)
        out[key] = p if prev is None else replace(prev, ltp=p.ltp or prev.ltp, ltt=p.ltt or prev.ltt,
                                                  volume=p.volume or prev.volume)
    return out


def _close_quietly(ws: Any) -> None:
    try:
        ws.close()
    except Exception as exc:  # closing a dead socket can raise; nothing to recover
        log.debug("option stream close: %s", exc)


# ----- the stream -------------------------------------------------------------------------------------------------
class OptionStream:
    """One broker connection for NIFTY's option quotes (and NIFTY, Bank Nifty and India VIX themselves): what it
    subscribes, the latest quote of each, and whether it is live enough to price from. The controller's ``step``
    (twice a second) starts and stops it and its ``halt`` closes it on a restart; the option snapshot's ``want`` and
    ``quotes`` (off the event loop) use it; its socket callbacks run on its own thread. It outlives a restart with the
    same login, so the day's connections are counted once."""

    def __init__(self, link: Link, ws_factory: WsFactory = default_ws_factory,
                 clock: Callable[[], float] = time.time) -> None:
        self.link = link
        self._factory = ws_factory
        self._clock = clock
        self._secrets = [s for s in link.secrets() if s]
        self._lock = threading.RLock()
        self._day = -1
        self._wanted: dict[str, None] = {}   # the keys asked for today, in order: each connection subscribes them all
        self._subscribed: set[str] = set()   # those this connection subscribed
        self._quotes: dict[str, Quote] = {}  # the latest of each since the connection opened
        self._ws: Any = None
        self._thread: threading.Thread | None = None
        self._run_id = 0                     # one a connection: a callback of an older one is ignored
        self._running = False
        self._halting = False                # the app is closing it (the window's end, the switch, a restart)
        self._connected = False
        self._opened_at: float | None = None
        self._ended_at: float | None = None
        self._last_frame: float | None = None
        self._newest: float | None = None    # the broker's newest time in a frame
        self._offset: float | None = None    # the smallest (received - broker time) of this connection: skew, latency
        self._refused: str | None = None
        self._stopped: str | None = None     # why it is off for the rest of the day
        self._feed_since: float | None = None
        self._enabled = True
        self.connects = 0                    # today's connections
        self.streamed = 0                    # today's quotes the stream priced, and those asked of the broker
        self.requested = 0
        self.error: str | None = None

    @property
    def running(self) -> bool:
        """Whether a connection is open or opening."""
        with self._lock:
            return self._running

    # ----- the snapshot's side (any thread) --------------------------------------------------------------------
    def want(self, keys: Iterable[str]) -> None:
        """Adds ``keys`` to the day's list (up to ``MAX_KEYS``) and, when connected, subscribes those of the list this
        connection has not (new ones, and a Kite contract whose token came with a later list)."""
        with self._lock:
            self._new_day(ist_day(int(self._clock())))  # a new day's first ask is kept, whichever comes first
            for key in keys:
                if key not in self._wanted and len(self._wanted) < MAX_KEYS:
                    self._wanted[key] = None
            ws = self._ws if self._connected and not self._halting else None
            pending = [k for k in self._wanted if k not in self._subscribed] if ws is not None else []
            run_id = self._run_id
        if not pending:
            return
        try:
            done = self.link.subscribe(ws, pending)
        except Exception as exc:  # the socket closing under it: the next connection subscribes them all
            log.warning("option stream: could not subscribe %d contracts: %s", len(pending), exc)
            return
        with self._lock:
            if run_id == self._run_id:
                self._subscribed.update(done)

    def quotes(self, keys: Iterable[str]) -> dict[str, Quote]:
        """The latest quote of each key it has, while it is live; nothing otherwise (they are asked of the broker)."""
        with self._lock:
            if self._not_live(self._clock()) is not None:
                return {}
            return {k: self._quotes[k] for k in keys if k in self._quotes}

    def count(self, streamed: int, requested: int) -> None:
        with self._lock:
            self.streamed += streamed
            self.requested += requested

    # ----- the controller's side (the event loop) --------------------------------------------------------------
    def step(self, feed_up: bool | None, enabled: bool) -> None:
        """Starts it when it may run, closes it when it may not, and stops it for the day when the stock feed drops
        under it. ``feed_up``: whether the stock feed is connected (None: it cannot say)."""
        with self._lock:
            now = self._clock()
            self._new_day(ist_day(int(now)))
            self._enabled = enabled
            self._feed_since = (self._feed_since or now) if feed_up else None
            if self._running:
                if self._halting:
                    return  # closing: it starts again, if it may, once the connection has ended
                if not feed_up:
                    self._halt("the stock feed dropped while it ran, so it stays off and leaves the stock feed a "
                               "connection free")
                elif not enabled or not in_window(now):
                    self._halt(None)
                return
            if self._refused is not None and self._stopped is None:
                self._stopped = self._refused
            elif self.connects >= MAX_CONNECTS and self._stopped is None:
                self._stopped = f"it connected {self.connects} times today, the most it may"
            if self._may_start(now):
                self._start()

    def halt(self, wait: float = HALT_WAIT_SEC) -> None:
        """Closes the connection and waits up to ``wait`` seconds for it to end (a restart: the stock feed's new
        connection must not meet this one). It may connect again later, as the day's rules allow."""
        with self._lock:
            thread = self._thread if self._running else None
            if thread is not None:
                self._halt(None)
        if thread is not None and wait > 0:
            thread.join(timeout=wait)

    def view(self) -> dict[str, Any]:
        """The recorder card's line on where the option prices come from."""
        with self._lock:
            now = self._clock()
            state, line = self._status(now)
            return {"state": state, "line": line, "window": "09:15-15:10", "streamed": self.streamed,
                    "requested": self.requested, "contracts": len(self._wanted), "connects": self.connects,
                    "error": self.error}

    # ----- inside -------------------------------------------------------------------------------------------------
    def _new_day(self, day: int) -> None:
        if day == self._day or self._running:
            return
        self._day, self._wanted, self.connects, self._refused, self._stopped = day, {}, 0, None, None
        self.streamed = self.requested = 0
        self._ended_at, self.error = None, None

    def _may_start(self, now: float) -> bool:
        if not self._enabled or self._stopped is not None or self.connects >= MAX_CONNECTS:
            return False
        if not in_window(now) or self._feed_since is None or now - self._feed_since < STEADY_SEC:
            return False
        wait = RETRY_SEC[min(self.connects, len(RETRY_SEC)) - 1] if self.connects else 0.0
        return self._ended_at is None or now - self._ended_at >= wait

    def _start(self) -> None:
        self._run_id += 1
        self.connects += 1
        self._running, self._halting, self._connected = True, False, False
        self._opened_at, self._ws = None, None
        self._thread = threading.Thread(target=self._run, args=(self._run_id,), daemon=True, name="option-stream")
        self._thread.start()

    def _halt(self, reason: str | None) -> None:
        if reason is not None and self._stopped is None:
            self._stopped = reason
            log.warning("option stream stopped for today: %s", reason)
        self._halting = True
        if self._ws is not None:
            threading.Thread(target=_close_quietly, args=(self._ws,), daemon=True, name="option-stream-close").start()

    def _not_live(self, now: float) -> str | None:
        """Why the stream cannot price now, in words; None when it can."""
        if not self._connected or self._halting:
            return "not connected"
        if self._last_frame is None or now - self._last_frame > SILENT_SEC:
            return f"nothing from it for {SILENT_SEC:.0f} s"
        if self._newest is not None and self._offset is not None:
            late = now - self._newest - self._offset
            if late > LAG_SEC:
                return f"{late:.0f} s late"
        return None

    def _status(self, now: float) -> tuple[str, str]:
        ask = "Option prices: asked for in one request each snapshot"
        if not self._enabled:
            return "off", f"{ask}; streaming is off (Settings, Trading ideas)."
        if self._stopped is not None:
            return "stopped", f"{ask} for the rest of today: {self._stopped}."
        if self._running:
            why = self._not_live(now)
            if why is None:
                return "live", (f"Option prices: streamed live on a connection of their own ({len(self._quotes)} "
                                "contracts); a contract the stream has not sent yet is asked for in the request.")
            return "late", f"{ask} for now ({why}); the stream takes over again by itself."
        sec = ist_seconds_of_day(int(now))
        if not is_session(ist_day(int(now))) or sec >= CLOSE_MIN * 60:
            return "done", (f"{ask} outside 09:15-15:10, so nothing new runs beside the stock feed at the pre-open "
                            "or at the 15:14 close; the stream runs 09:15-15:10 on trading days.")
        if sec < OPEN_MIN * 60:
            return "waiting", f"{ask} until 09:15, when the stream starts."
        return "waiting", f"{ask} until the stream connects (a minute after the stock feed is up)."

    def _scrub(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, "***")
        return text[:160]

    def _run(self, run_id: int) -> None:
        def mine() -> bool:
            return run_id == self._run_id and not self._halting

        def on_open(ws: Any) -> None:
            with self._lock:
                ok = mine()
                if ok:
                    self._connected, self._opened_at, self._quotes = True, self._clock(), {}
                    self._last_frame = self._newest = self._offset = None
                    self._subscribed = set()
                    keys = list(self._wanted)
            if not ok:  # halted while it connected: close at once, so no connection is left open
                _close_quietly(ws)
                return
            log.info("option stream connected (%s)", self.link.broker)
            try:
                done = self.link.subscribe(ws, keys)
            except Exception as exc:  # the socket closing at once: it reconnects, or stops, as any drop
                log.warning("option stream: could not subscribe: %s", exc)
                return
            with self._lock:
                if run_id == self._run_id:
                    self._subscribed.update(done)

        def on_message(ws: Any, message: bytes | str) -> None:
            if not isinstance(message, bytes):
                with self._lock:
                    if mine():
                        self.error = self._scrub(str(message))
                return
            now = self._clock()
            try:
                at, full, partial = self.link.decode(message)
            except (ValueError, struct.error, IndexError, KeyError) as exc:
                log.warning("option stream: undecodable frame (%s)", exc)
                return
            with self._lock:
                ok = mine()
                if ok:
                    self._last_frame = now
                    if at:
                        self._newest = max(self._newest or 0.0, at)
                        self._offset = now - at if self._offset is None else min(self._offset, now - at)
                    self._quotes.update(merged(self._quotes, full, partial))
            if not ok:
                _close_quietly(ws)

        def on_error(_ws: Any, error: Any) -> None:
            status = getattr(error, "status_code", None)
            with self._lock:
                if run_id != self._run_id or self._halting:
                    return
                self.error = self._scrub(f"{type(error).__name__}: {error}")
                if status:
                    self._refused = f"the broker refused its connection (HTTP {status})"

        def on_close(_ws: Any, _code: Any, _reason: Any) -> None:
            with self._lock:
                if run_id == self._run_id:
                    self._connected = False

        try:
            url, header = self.link.connect()
            ws = self._factory(url, header, on_open, on_message, on_error, on_close)
            with self._lock:
                go = mine()
                if go:
                    self._ws = ws
            if go:
                ws.run_forever(ping_interval=PING_INTERVAL_SEC, ping_timeout=PING_TIMEOUT_SEC)
        except Exception as exc:  # a failed connection counts towards the day's three
            with self._lock:
                if run_id == self._run_id:
                    self.error = self._scrub(f"{type(exc).__name__}: {exc}")
        finally:
            self._ended(run_id)

    def _ended(self, run_id: int) -> None:
        with self._lock:
            if run_id != self._run_id:
                return
            now = self._clock()
            opened = self._opened_at
            if not self._halting and self._refused is None and opened is not None and now - opened < QUICK_SEC:
                self._refused = f"the broker closed its connection {now - opened:.0f} s after it opened"
            self._connected, self._ws, self._running, self._ended_at = False, None, False, now
            self._halting = False
            log.info("option stream closed (%s)", self.link.broker)
