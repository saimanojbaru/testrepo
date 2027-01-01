"""The NIFTY option stream (0.24.0): both brokers' frames, when it connects and when it must not, the health checks
that send a snapshot back to the quote request, the day's limits, and how the desk, the recorder, the shadow bucket,
the settings and the controller use it. The stock feed's code is not touched, so nothing here exercises it."""

from __future__ import annotations

import ast
import asyncio
import json
import re
import struct
import threading
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from obscan.chainrec import COLUMNS, CONTEXT, OLD_COLUMNS, SOURCE_COLUMNS, ChainRecorder, Snapshot, index_contract
from obscan.controller import Controller
from obscan.feeds import optionstream as os_
from obscan.feeds import protowire as pw
from obscan.feeds.kite import DEPTH_OFFSET
from obscan.feeds.optionstream import (
    KiteLink,
    OptionStream,
    UpstoxLink,
    in_window,
    kite_quotes,
    link_for,
    merged,
    upstox_quotes,
)
from obscan.feeds.simulator import SimulatedFeed
from obscan.options import Contract, OptionDesk, Quote, kite_contracts
from obscan.settings import Settings, SettingsStore, apply_update, from_dict, public_view
from obscan.shadow import snap
from obscan.timeutil import day_start_utc
from tests.fakes import FakeHttp
from tests.test_brokers import entry, kite_full_packet, ltpc
from tests.test_flow import _imports
from tests.test_options import KITE_CSV


def day_of(y: int, m: int, d: int) -> int:
    return (date(y, m, d) - date(1970, 1, 1)).days


def at(hh: int, mm: int, day: int, ss: int = 0) -> int:
    return day_start_utc(day) + hh * 3600 + mm * 60 + ss


TUE, WED, SAT = day_of(2026, 12, 29), day_of(2026, 12, 30), day_of(2027, 1, 2)
OPT, IDX = "NSE_FO|54321", "NSE_INDEX|Nifty 50"


# ----- frames ---------------------------------------------------------------------------------------------------------
def full_feed(ltp: float, ltt_ms: int, bid: float, bid_q: int, ask: float, ask_q: int, vtt: int, oi: float) -> bytes:
    best = pw.enc_varint(1, bid_q) + pw.enc_double(2, bid) + pw.enc_varint(3, ask_q) + pw.enc_double(4, ask)
    second = pw.enc_varint(1, 5) + pw.enc_double(2, bid - 1) + pw.enc_varint(3, 5) + pw.enc_double(4, ask + 1)
    level = pw.enc_bytes(1, best) + pw.enc_bytes(1, second)
    market = (pw.enc_bytes(1, ltpc(ltp, ltt_ms)) + pw.enc_bytes(2, level) + pw.enc_varint(6, vtt)
              + pw.enc_double(7, oi))
    return pw.enc_bytes(2, pw.enc_bytes(1, market))


def index_feed(ltp: float, ltt_ms: int) -> bytes:
    return pw.enc_bytes(2, pw.enc_bytes(2, pw.enc_bytes(1, ltpc(ltp, ltt_ms))))


def ltp_feed(ltp: float, ltt_ms: int) -> bytes:
    return pw.enc_bytes(1, ltpc(ltp, ltt_ms))


def upstox_frame(sent: float, *entries: bytes) -> bytes:
    return b"".join(entries) + pw.enc_varint(3, int(sent * 1000))


def kite_index_packet(ltp_paise: int, ts_epoch: int) -> bytes:
    return struct.pack(">8I", 256265, ltp_paise, 0, 0, 0, 0, 0, ts_epoch)


def kite_frame(*packets: bytes) -> bytes:
    return struct.pack(">H", len(packets)) + b"".join(struct.pack(">H", len(p)) + p for p in packets)


def test_upstox_frames_give_the_book_with_its_quantities_and_the_index_its_last_price() -> None:
    t = at(10, 0, TUE)
    frame = upstox_frame(t + 0.25, entry(OPT, full_feed(112.5, t * 1000, 112.4, 650, 112.6, 975, 6_500_000, 1.25e6)),
                         entry(IDX, index_feed(26012.35, t * 1000)), entry("NSE_FO|9", ltp_feed(3.5, t * 1000)))
    sent, full, partial = upstox_quotes(frame)
    assert sent == t + 0.25
    assert full == {OPT: Quote(112.5, 112.4, 112.6, 1.25e6, 6_500_000.0, t, bid_qty=650.0, ask_qty=975.0,
                               src="stream", bid_qty5=655.0, ask_qty5=980.0)}  # its two levels (650 and 5), summed
    assert partial[IDX] == Quote(26012.35, None, None, ltt=t, src="stream") and partial["NSE_FO|9"].ltp == 3.5
    assert upstox_quotes(entry(OPT, pw.enc_bytes(2, pw.enc_bytes(1, b"")))) == (None, {}, {})  # nothing priced
    with pytest.raises(ValueError):
        upstox_quotes(b"\x0b")


def test_kite_frames_read_the_book_quantities_from_the_depth_and_the_exchange_time() -> None:
    t = at(10, 0, TUE)
    keys = {1234: "NFO:NIFTY26D2926000CE", 256265: "NSE:NIFTY 50"}
    frame = kite_frame(kite_full_packet(1234, 11250, 6_500_000, 11240, 11260, t, oi=1_250_000),
                       kite_index_packet(2601235, t + 1), kite_full_packet(999, 100, 1, 99, 101, t + 2))
    newest, full, partial = kite_quotes(frame, keys)
    assert newest == t + 2  # the newest exchange time in the frame, a contract it does not hold included
    assert full == {"NFO:NIFTY26D2926000CE": Quote(112.5, 112.4, 112.6, 1_250_000.0, 6_500_000.0, t - 1,
                                                   bid_qty=10.0, ask_qty=10.0, src="stream", bid_qty5=50.0,
                                                   ask_qty5=50.0)}  # five levels of 10 a side
    assert partial == {"NSE:NIFTY 50": Quote(26012.35, None, None, src="stream")}
    assert kite_quotes(b"\x00", keys) == (None, {}, {})  # the idle heartbeat


def test_the_five_level_quantities_sum_each_side_of_the_book_and_no_more() -> None:
    t = at(10, 0, TUE)
    bids, asks = (10, 20, 30, 40, 50), (11, 12, 13, 14, 15)
    depth = b"".join(struct.pack(">IIHH", q, 11240 - i, 1, 0) for i, q in enumerate(bids))
    depth += b"".join(struct.pack(">IIHH", q, 11260 + i, 1, 0) for i, q in enumerate(asks))
    packet = kite_full_packet(1234, 11250, 6_500_000, 11240, 11260, t)[:DEPTH_OFFSET] + depth
    q = kite_quotes(kite_frame(packet), {1234: "NFO:X"})[1]["NFO:X"]
    assert (q.bid_qty, q.bid_qty5, q.ask_qty, q.ask_qty5) == (10.0, 150.0, 11.0, 65.0)  # bids then offers, by offset
    levels = b"".join(pw.enc_bytes(1, pw.enc_varint(1, 100 * (i + 1)) + pw.enc_double(2, 112.4 - i)
                                   + pw.enc_varint(3, 10 * (i + 1)) + pw.enc_double(4, 112.6 + i)) for i in range(6))
    market = pw.enc_bytes(1, ltpc(112.5, t * 1000)) + pw.enc_bytes(2, levels) + pw.enc_double(7, 1.0)
    q = upstox_quotes(upstox_frame(t, entry(OPT, pw.enc_bytes(2, pw.enc_bytes(1, market)))))[1][OPT]
    assert (q.bid_qty, q.bid_qty5, q.ask_qty, q.ask_qty5) == (100.0, 1500.0, 10.0, 150.0)  # a deeper book: best five


def test_a_last_price_alone_refreshes_the_quote_held_and_keeps_its_book() -> None:
    held = {OPT: Quote(10.0, 9.9, 10.1, 5.0, 100.0, 50, bid_qty=65.0, ask_qty=130.0, src="stream")}
    out = merged(held, {}, {OPT: Quote(10.2, None, None, 0.0, 0.0, 60, src="stream"),
                            IDX: Quote(26000.0, None, None, src="stream")})
    assert out[OPT] == Quote(10.2, 9.9, 10.1, 5.0, 100.0, 60, bid_qty=65.0, ask_qty=130.0, src="stream")
    assert out[IDX].ltp == 26000.0
    book = Quote(11.0, 10.9, 11.1, src="stream")
    assert merged(held, {OPT: book}, {})[OPT] is book


# ----- links ----------------------------------------------------------------------------------------------------------
class Sock:
    """websocket.WebSocketApp's stand-in: opens (or fails as told), then stays open until closed; the test plays the
    broker's frames into it."""

    def __init__(self, url: str, header: dict[str, str], on_open: Callable[..., Any], on_message: Callable[..., Any],
                 on_error: Callable[..., Any], on_close: Callable[..., Any], error: Any = None,
                 gate: threading.Event | None = None) -> None:
        self.url, self.header = url, header
        self.on_open, self.on_message, self.on_error, self.on_close = on_open, on_message, on_error, on_close
        self.error, self.gate = error, gate
        self.sent: list[tuple[Any, int]] = []
        self.opened, self.closed, self.ended = threading.Event(), threading.Event(), threading.Event()

    def send(self, data: Any, opcode: int = 0x1) -> None:
        self.sent.append((data, opcode))

    def run_forever(self, ping_interval: Any = None, ping_timeout: Any = None) -> None:
        try:
            if self.gate is not None:
                self.gate.wait(5)
            if self.error is not None:
                self.on_error(self, self.error)
                self.on_close(self, None, None)
                return
            self.on_open(self)
            self.opened.set()
            self.closed.wait(10)
            self.on_close(self, 1000, "closed")
        finally:
            self.ended.set()

    def close(self) -> None:
        self.closed.set()

    def play(self, frame: bytes | str) -> None:
        self.on_message(self, frame)


def maker(socks: list[Sock], **kw: Any) -> Callable[..., Sock]:
    def factory(url: str, header: dict[str, str], on_open: Any, on_message: Any, on_error: Any, on_close: Any) -> Sock:
        sock = Sock(url, header, on_open, on_message, on_error, on_close, **kw)
        socks.append(sock)
        return sock

    return factory


def until(check: Callable[[], bool], timeout: float = 3.0) -> bool:
    deadline = time.time() + timeout
    while not check():
        if time.time() > deadline:
            return False
        time.sleep(0.005)
    return True


def subscribed(sock: Sock) -> list[list[str]]:
    return [json.loads(data)["data"]["instrumentKeys"] for data, _ in sock.sent]


def test_each_broker_has_its_link_and_the_practice_feeds_none() -> None:
    upstox = link_for("upstox", "", "TOK", lambda k: None)
    assert isinstance(upstox, UpstoxLink) and upstox.connect() == (os_.FEED_URL, {"Authorization": "Bearer TOK"})
    kite = link_for("kite", "KEY", "TOK", lambda k: None)
    assert isinstance(kite, KiteLink)
    url, header = kite.connect()
    assert url == f"{os_.SOCKET_URL}?api_key=KEY&access_token=TOK" and header == {"X-Kite-Version": "3"}
    assert link_for("sim", "KEY", "TOK", lambda k: None) is None
    assert link_for("upstox", "", "", lambda k: None) is None and link_for("kite", "", "TOK", lambda k: None) is None


def test_kite_subscribes_by_token_in_full_mode_and_skips_a_contract_without_one() -> None:
    tokens = {"NFO:A": 11}
    link = KiteLink("KEY", "TOK", tokens.get)
    sock = Sock("u", {}, *(lambda *a: None,) * 4)
    assert link.subscribe(sock, ["NFO:A", "NFO:B", "NSE:NIFTY 50"]) == ["NFO:A", "NSE:NIFTY 50"]
    assert [json.loads(d) for d, _ in sock.sent] == [{"a": "subscribe", "v": [11, 256265]},
                                                    {"a": "mode", "v": ["full", [11, 256265]]}]
    assert link.subscribe(sock, ["NFO:B"]) == [] and len(sock.sent) == 2  # nothing to send
    assert link.decode(kite_frame(kite_full_packet(11, 500, 1, 490, 510, at(10, 0, TUE))))[1]["NFO:A"].bid == 4.9


def test_kite_streams_bank_nifty_and_india_vix_by_their_index_tokens() -> None:
    link = KiteLink("KEY", "TOK", {"NFO:A": 11}.get)
    sock = Sock("u", {}, *(lambda *a: None,) * 4)
    assert link.subscribe(sock, ["NSE:NIFTY 50", "NSE:NIFTY BANK", "NSE:INDIA VIX"]) == [
        "NSE:NIFTY 50", "NSE:NIFTY BANK", "NSE:INDIA VIX"]  # a snapshot's three indices: none falls back to a request
    assert json.loads(sock.sent[0][0]) == {"a": "subscribe", "v": [256265, 260105, 264969]}
    t = at(10, 0, TUE)
    frame = kite_frame(struct.pack(">8I", 260105, 5932160, 0, 0, 0, 0, 0, t),
                       struct.pack(">8I", 264969, 1342, 0, 0, 0, 0, 0, t))
    partial = link.decode(frame)[2]
    assert (partial["NSE:NIFTY BANK"].ltp, partial["NSE:INDIA VIX"].ltp) == (59321.6, 13.42)
    asked = {index_contract("kite", s).key for s in ("NIFTY", *CONTEXT)}  # type: ignore[union-attr]
    assert set(os_.KITE_INDEX_TOKENS) == asked  # every index a Kite snapshot asks has its token, and no other
    assert all(t % 256 == 9 for t in os_.KITE_INDEX_TOKENS.values())  # exchange token * 256 + 9: NSE indices


def test_the_window_is_0915_to_1510_on_trading_days() -> None:
    assert not in_window(at(9, 14, TUE, 59)) and in_window(at(9, 15, TUE))
    assert in_window(at(15, 9, TUE, 59)) and not in_window(at(15, 10, TUE))
    assert not in_window(at(11, 0, SAT))


# ----- the stream -----------------------------------------------------------------------------------------------------
def started(now: list[float], socks: list[Sock], **kw: Any) -> OptionStream:
    """A stream on Upstox at 09:15 whose stock feed has just connected, stepped to 09:16 so that it connects."""
    stream = OptionStream(UpstoxLink("SECRET-TOKEN"), maker(socks, **kw), clock=lambda: now[0])
    now[0] = at(9, 15, TUE)
    stream.want([OPT, IDX])  # before its first step: kept
    stream.step(True, True)
    now[0] = at(9, 15, TUE, 59)
    stream.step(True, True)
    assert socks == []  # the stock feed has been up 59 s: not yet
    now[0] = at(9, 16, TUE)
    stream.step(True, True)
    assert until(lambda: bool(socks)) and stream.running
    return stream


def test_it_connects_a_minute_after_the_stock_feed_subscribes_all_and_prices_from_the_stream() -> None:
    now: list[float] = [0.0]
    socks: list[Sock] = []
    stream = started(now, socks)
    sock = socks[0]
    assert until(sock.opened.is_set) and sock.header == {"Authorization": "Bearer SECRET-TOKEN"}
    assert until(lambda: subscribed(sock) == [[OPT, IDX]]) and sock.sent[0][1] == os_.OPCODE_BINARY
    assert stream.quotes([OPT]) == {}  # nothing sent yet: still asked of the broker
    t = now[0]
    sock.play(upstox_frame(t - 0.2, entry(OPT, full_feed(100.0, int(t * 1000), 99.9, 65, 100.1, 130, 10, 5.0)),
                           entry(IDX, index_feed(26000.0, int(t * 1000)))))
    got = stream.quotes([OPT, IDX, "NSE_FO|1"])
    assert set(got) == {OPT, IDX} and got[OPT].src == "stream" and got[OPT].bid_qty == 65.0
    view = stream.view()
    assert view["state"] == "live" and "connection of their own" in view["line"] and view["connects"] == 1
    stream.want(["NSE_FO|1"])  # a strike the band reaches later is subscribed at once
    assert subscribed(sock)[-1] == ["NSE_FO|1"]
    stream.count(2, 1)
    assert stream.view()["streamed"] == 2 and stream.view()["requested"] == 1
    sock.play(b"\x0b")  # an undecodable frame is skipped
    sock.play('{"type": "error", "data": "bad SECRET-TOKEN"}')
    assert stream.view()["error"] == '{"type": "error", "data": "bad ***"}'  # the login never shown
    stream.halt()
    assert sock.closed.is_set() and not stream.running


def test_a_silent_or_late_stream_hands_each_snapshot_back_to_the_request() -> None:
    now: list[float] = [0.0]
    socks: list[Sock] = []
    stream = started(now, socks)
    sock = socks[0]
    assert until(sock.opened.is_set)
    t0 = now[0]
    sock.play(upstox_frame(t0 - 0.2, entry(OPT, full_feed(100.0, int(t0 * 1000), 99.9, 65, 100.1, 130, 10, 5.0))))
    assert OPT in stream.quotes([OPT])
    now[0] = t0 + 5.5
    assert stream.quotes([OPT]) == {} and stream.view()["state"] == "late"
    assert "nothing from it for 5 s" in stream.view()["line"] and "takes over again by itself" in stream.view()["line"]
    now[0] = t0 + 10
    sock.play(upstox_frame(t0 + 5, entry(OPT, full_feed(101.0, int(t0 * 1000), 100.9, 65, 101.1, 130, 10, 5.0))))
    assert stream.quotes([OPT]) == {} and "5 s late" in stream.view()["line"]  # 4.8 s behind the broker's clock
    sock.play(upstox_frame(t0 + 9.9, entry(OPT, full_feed(102.0, int(t0 * 1000), 101.9, 65, 102.1, 130, 10, 5.0))))
    assert stream.quotes([OPT])[OPT].ltp == 102.0  # caught up: streamed again
    stream.halt()


def test_the_stock_feed_dropping_under_it_stops_it_for_the_day() -> None:
    now: list[float] = [0.0]
    socks: list[Sock] = []
    stream = started(now, socks)
    assert until(socks[0].opened.is_set)
    now[0] += 1
    stream.step(False, True)
    assert until(lambda: not stream.running) and socks[0].closed.is_set()
    view = stream.view()
    assert view["state"] == "stopped" and "the stock feed dropped while it ran" in view["line"]
    assert "for the rest of today" in view["line"]
    now[0] += 3600
    stream.step(True, True)
    now[0] += 120
    stream.step(True, True)
    assert len(socks) == 1 and stream.quotes([OPT]) == {}
    now[0] = at(9, 15, WED)  # the next session: a new day, all limits reset
    stream.step(True, True)
    now[0] = at(9, 16, WED)
    stream.step(True, True)
    assert until(lambda: len(socks) == 2) and stream.view()["connects"] == 1
    assert until(socks[1].opened.is_set) and subscribed(socks[1]) == []  # yesterday's contracts are not asked again
    stream.halt()


def test_a_refusal_is_never_retried_that_day() -> None:
    refusal = type("WebSocketBadStatusException", (Exception,), {"status_code": 429})("Handshake status 429")
    now: list[float] = [0.0]
    socks: list[Sock] = []
    stream = started(now, socks, error=refusal)
    assert until(lambda: not stream.running)
    now[0] += 600
    stream.step(True, True)
    assert len(socks) == 1
    view = stream.view()
    assert view["state"] == "stopped" and "refused its connection (HTTP 429)" in view["line"]
    assert view["error"] == "WebSocketBadStatusException: Handshake status 429"


def test_a_close_within_ten_seconds_of_opening_counts_as_a_refusal() -> None:
    now: list[float] = [0.0]
    socks: list[Sock] = []
    stream = started(now, socks)
    assert until(socks[0].opened.is_set)
    now[0] += 3
    socks[0].close()  # the broker hangs up at once
    assert until(lambda: not stream.running)
    now[0] += 600
    stream.step(True, True)
    assert len(socks) == 1 and "closed its connection 3 s after it opened" in stream.view()["line"]


def test_drops_reconnect_after_30_then_60_seconds_and_the_third_connection_is_the_last() -> None:
    now: list[float] = [0.0]
    socks: list[Sock] = []
    stream = started(now, socks)
    for wait in (30, 60):
        made = len(socks)
        assert until(socks[-1].opened.is_set)
        now[0] += 100
        socks[-1].close()  # a drop after a while: not a refusal
        assert until(lambda: not stream.running)
        now[0] += wait - 1
        stream.step(True, True)
        assert not stream.running
        now[0] += 1
        stream.step(True, True)
        assert stream.running
        assert until(lambda made=made: len(socks) > made)
    assert until(socks[-1].opened.is_set)
    now[0] += 100
    socks[-1].close()
    assert until(lambda: not stream.running)
    now[0] += 3600
    stream.step(True, True)
    assert len(socks) == 3 and "it connected 3 times today, the most it may" in stream.view()["line"]


def test_at_1510_it_closes_and_after_that_every_snapshot_is_a_request() -> None:
    now: list[float] = [0.0]
    socks: list[Sock] = []
    stream = started(now, socks)
    assert until(socks[0].opened.is_set)
    now[0] = at(15, 9, TUE, 59)
    stream.step(True, True)
    assert stream.running
    now[0] = at(15, 10, TUE)
    stream.step(True, True)
    assert until(lambda: not stream.running) and socks[0].closed.is_set()
    stream.step(True, True)
    view = stream.view()
    assert view["state"] == "done" and "15:14 close" in view["line"] and len(socks) == 1
    now[0] = at(9, 0, WED)
    stream.step(False, True)  # the next morning, the stock feed not up yet
    assert stream.view()["state"] == "waiting" and "until 09:15" in stream.view()["line"]
    now[0] = at(9, 15, WED, 30)
    stream.step(True, True)  # in the window, the stock feed just up
    assert "a minute after the stock feed is up" in stream.view()["line"] and len(socks) == 1


def test_the_switch_keeps_it_closed_and_closes_it() -> None:
    now: list[float] = [at(9, 15, TUE)]
    socks: list[Sock] = []
    stream = OptionStream(UpstoxLink("T"), maker(socks), clock=lambda: now[0])
    stream.step(True, False)
    now[0] = at(10, 0, TUE)
    stream.step(True, False)
    assert socks == [] and stream.view()["state"] == "off" and "streaming is off" in stream.view()["line"]
    stream = started(now, socks)
    assert until(socks[-1].opened.is_set)
    stream.step(True, False)
    assert until(lambda: not stream.running) and stream.view()["state"] == "off"


def test_a_stop_while_it_connects_leaves_no_connection_open() -> None:
    gate = threading.Event()
    now: list[float] = [0.0]
    socks: list[Sock] = []
    stream = started(now, socks, gate=gate)
    assert until(lambda: stream._ws is not None)  # the socket made, the broker not answered yet
    stream.halt(wait=0)  # the restart's halt
    stream.step(False, True)  # the old stock feed is closing: not a drop under a running stream
    gate.set()
    assert until(socks[0].ended.is_set) and socks[0].closed.is_set() and subscribed(socks[0]) == []
    assert until(lambda: not stream.running) and stream.view()["state"] == "waiting"
    assert stream.halt() is None  # nothing running: nothing to do


def test_a_stop_before_the_socket_runs_never_opens_it() -> None:
    now: list[float] = [at(9, 15, TUE)]
    socks: list[Sock] = []
    holder: list[OptionStream] = []

    def factory(*args: Any) -> Sock:
        sock = Sock(*args)
        socks.append(sock)
        holder[0].halt(wait=0)  # the halt lands between making the socket and running it
        return sock

    stream = OptionStream(UpstoxLink("T"), factory, clock=lambda: now[0])
    holder.append(stream)
    stream.step(True, True)
    now[0] = at(9, 16, TUE)
    stream.step(True, True)
    assert until(lambda: bool(socks)) and until(lambda: not stream.running)
    assert not socks[0].opened.is_set() and stream.view()["state"] == "waiting" and stream.connects == 1


# ----- the desk -------------------------------------------------------------------------------------------------------
class Held:
    """The stream as the desk sees it: what it holds, and what was wanted and counted."""

    def __init__(self, held: dict[str, Quote]) -> None:
        self.held = held
        self.wanted: list[list[str]] = []
        self.counted: list[tuple[int, int]] = []

    def want(self, keys: Any) -> None:
        self.wanted.append(list(keys))

    def quotes(self, keys: Any) -> dict[str, Quote]:
        return {k: self.held[k] for k in keys if k in self.held}

    def count(self, streamed: int, requested: int) -> None:
        self.counted.append((streamed, requested))


def upstox_rest(url: str, _data: Any) -> dict[str, Any]:
    keys = url.split("instrument_key=")[1].replace("%7C", "|").replace("%2C", ",").split(",")
    return {"status": "success", "data": {k: {"instrument_token": k, "last_price": 50.0, "volume": 1, "oi": 2,
                                              "depth": {"buy": [{"price": 49.9, "quantity": 65}],
                                                        "sell": [{"price": 50.1, "quantity": 65}]}} for k in keys}}


def contract(key: str) -> Contract:
    return Contract(key, "NIFTY", "CE", 26000.0, at(15, 30, TUE), 65, key)


def test_a_live_ask_takes_what_the_stream_has_and_requests_only_the_rest() -> None:
    http = FakeHttp({"/v2/market-quote/quotes": upstox_rest})
    desk = OptionDesk("upstox", http, token="t", clock=lambda: at(10, 0, TUE))
    streamed = Quote(100.0, 99.9, 100.1, src="stream")
    desk.stream = Held({OPT: streamed})
    got = desk.quotes([contract(OPT), contract("NSE_FO|2")], 26000.0, live=True)
    assert got[OPT] is streamed and got["NSE_FO|2"].src == "request" and got["NSE_FO|2"].bid == 49.9
    assert len(http.calls) == 1 and "NSE_FO%7C2" in http.calls[0][1] and "54321" not in http.calls[0][1]
    assert desk.stream.wanted == [[OPT, "NSE_FO|2"]] and desk.stream.counted == [(1, 1)]
    got = desk.quotes([contract(OPT)], 26000.0)  # a plan's ask: never the stream, and its price was never cached
    assert got[OPT].src == "request" and len(http.calls) == 2 and desk.stream.wanted == [[OPT, "NSE_FO|2"]]
    desk.stream = Held({OPT: streamed, "NSE_FO|2": streamed})
    assert set(desk.quotes([contract(OPT), contract("NSE_FO|2")], 0.0, live=True)) == {OPT, "NSE_FO|2"}
    assert len(http.calls) == 2 and desk.stream.counted == [(2, 0)]  # all streamed: no request


def test_kite_tokens_come_with_the_days_contract_list() -> None:
    tokens: dict[str, int] = {}
    listed = kite_contracts(KITE_CSV, "NFO", {"NIFTY"}, tokens)
    assert [c.key for c in listed] == ["NFO:NIFTY26D2225900CE"] and tokens == {"NFO:NIFTY26D2225900CE": 1}
    desk = OptionDesk("kite", FakeHttp({"/instruments/NFO": KITE_CSV.encode()}), api_key="k", token="t",
                      clock=lambda: at(10, 0, TUE))
    assert desk.token_of("NFO:NIFTY26D2225900CE") is None
    desk.contracts("NIFTY", 25900.0, set())
    assert desk.token_of("NFO:NIFTY26D2225900CE") == 1 and desk.token_of("NFO:OTHER") is None


def test_a_kite_contract_whose_token_comes_later_is_subscribed_on_the_next_ask() -> None:
    tokens: dict[str, int] = {}
    now: list[float] = [at(9, 15, TUE)]
    socks: list[Sock] = []
    stream = OptionStream(KiteLink("K", "T", tokens.get), maker(socks), clock=lambda: now[0])
    stream.want(["NFO:A", "NSE:NIFTY 50"])
    stream.step(True, True)
    now[0] = at(9, 16, TUE)
    stream.step(True, True)
    assert until(lambda: bool(socks) and socks[0].opened.is_set())
    assert until(lambda: len(socks[0].sent) == 2) and json.loads(socks[0].sent[0][0])["v"] == [256265]
    tokens["NFO:A"] = 7  # the desk's list has loaded
    stream.want([])
    assert json.loads(socks[0].sent[2][0]) == {"a": "subscribe", "v": [7]}
    stream.want([])
    assert len(socks[0].sent) == 4  # subscribed once
    now[0] += 1
    socks[0].play(kite_frame(kite_full_packet(7, 500, 1, 490, 510, int(now[0]))))
    assert stream.quotes(["NFO:A"])["NFO:A"].bid == 4.9
    stream.halt()


# ----- the recorder, the shadow bucket and the settings -------------------------------------------------------------
def option(strike: float) -> Contract:
    return Contract(f"NSE_FO|{int(strike)}", "NIFTY", "CE", strike, at(15, 30, TUE), 65, "x")


def test_the_recorder_says_where_each_price_came_from_and_keeps_an_old_files_columns(tmp_path: Path) -> None:
    c1, c2 = option(26000.0), option(26050.0)
    snapshot = Snapshot(at(10, 0, TUE), 26000.0, [c1, c2], {c1.key: Quote(10.0, 9.9, 10.1, src="stream"),
                                                            c2.key: Quote(5.0, 4.9, 5.1)})
    rec = ChainRecorder(tmp_path / "chain")
    assert rec.write(snapshot) == 2
    text = (tmp_path / "chain" / "nifty-chain-2026-12-29.csv").read_text(encoding="utf-8").splitlines()
    assert text[0] == ",".join(COLUMNS) and "source" in COLUMNS and COLUMNS[-2:] == ("bid_qty5", "ask_qty5")
    src = COLUMNS.index("source")
    assert text[1].split(",")[src] == "stream" and text[2].split(",")[src] == "request"
    assert all(len(r.split(",")) == len(COLUMNS) for r in text)
    old = tmp_path / "old"
    old.mkdir()
    (old / "nifty-chain-2026-12-29.csv").write_text(",".join(OLD_COLUMNS) + "\n", encoding="utf-8")
    rec = ChainRecorder(old)
    rec.write(snapshot)
    rec.write(snapshot)
    rows = (old / "nifty-chain-2026-12-29.csv").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 5 and all(len(r.split(",")) == len(OLD_COLUMNS) for r in rows)  # begun by 0.23: as it was
    mid = tmp_path / "mid"
    mid.mkdir()
    (mid / "nifty-chain-2026-12-29.csv").write_text(",".join(SOURCE_COLUMNS) + "\n", encoding="utf-8")
    ChainRecorder(mid).write(snapshot)
    rows = (mid / "nifty-chain-2026-12-29.csv").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 3 and all(len(r.split(",")) == len(SOURCE_COLUMNS) for r in rows)  # begun by 0.24-0.25
    assert rows[1].endswith(",stream")


def test_each_kept_shadow_quote_says_where_it_came_from() -> None:
    assert snap(5, Quote(10.0, 9.9, 10.1, ltt=4, src="stream")) == {"ts": 5, "last": 10.0, "bid": 9.9, "ask": 10.1,
                                                                   "ltt": 4, "src": "stream"}
    assert snap(5, Quote(10.0, None, None))["src"] == "request" and snap(5, None) is None


def test_the_stream_switch_is_on_by_default_and_saved() -> None:
    assert Settings().strategies.stream is True
    assert from_dict({"strategies": {"stream": "off"}}).strategies.stream is False
    off = apply_update(Settings(), {"strategies": {"stream": False}})
    assert off.strategies.stream is False and public_view(off, 0)["strategies"]["stream"] is False
    assert apply_update(off, {"strategies": {"alerts": False}}).strategies.stream is False  # kept when not sent


# ----- the controller -------------------------------------------------------------------------------------------------
class Fake:
    """A stream that records how the controller drives it."""

    made: list[Fake] = []

    def __init__(self, link: Any) -> None:
        self.link = link
        self.steps: list[tuple[Any, bool]] = []
        self.halts = 0
        Fake.made.append(self)

    def step(self, feed_up: Any, enabled: bool) -> None:
        self.steps.append((feed_up, enabled))

    def halt(self, wait: float = 4.0) -> None:
        self.halts += 1

    def view(self) -> dict[str, Any]:
        return {"state": "live", "line": "Option prices: streamed.", "streamed": 3, "requested": 1}

    def want(self, keys: Any) -> None:
        return None

    def quotes(self, keys: Any) -> dict[str, Quote]:
        return {}

    def count(self, streamed: int, requested: int) -> None:
        return None


def broker_feed() -> SimulatedFeed:
    feed = SimulatedFeed(symbols=["AAA"], seed=3, warmup_days=1, speed=1e9, live_days=1)
    feed.name = "upstox"  # type: ignore[misc]  # stands in for the broker's feed: only its name is read here
    return feed


def test_the_controller_keeps_one_stream_a_login_and_attaches_it_only_when_switched_on(tmp_path: Path) -> None:
    Fake.made = []
    store = SettingsStore(tmp_path / "s.json")
    settings = Settings(feed="upstox").with_auth("upstox", access_token="TOK1")
    store.save(settings)
    controller = Controller(store=store, feed_factory=broker_feed, stream_factory=Fake)  # type: ignore[arg-type]
    assert controller._option_stream(settings, "simulated") is None
    rt = controller._build(settings)
    assert controller.stream is Fake.made[0] and rt.options.stream is Fake.made[0]
    assert isinstance(Fake.made[0].link, UpstoxLink)
    off = apply_update(settings, {"strategies": {"stream": False}})
    rt = controller._build(off)
    assert controller.stream is Fake.made[0] and rt.options.stream is None and len(Fake.made) == 1  # same login
    controller._build(settings.with_auth("upstox", access_token="TOK2"))
    assert len(Fake.made) == 2 and controller.stream is Fake.made[1]  # a new login: a new stream


def test_the_controller_steps_the_stream_shows_it_and_closes_it_first_on_stop(tmp_path: Path) -> None:
    Fake.made = []
    store = SettingsStore(tmp_path / "s.json")
    store.save(Settings(feed="upstox").with_auth("upstox", access_token="TOK"))
    controller = Controller(store=store, feed_factory=broker_feed, stream_factory=Fake)  # type: ignore[arg-type]

    async def body() -> None:
        await controller.start()
        stream = Fake.made[0]
        assert any(t.get_coro().__name__ == "_stream_loop" for t in controller._tasks)  # type: ignore[union-attr]
        controller.runtime.feed.connected = True  # type: ignore[union-attr]
        controller.stream_step()
        assert stream.steps[-1] == (True, True)
        chain = controller.strategies_message()["chain"]
        assert chain["stream"]["line"] == "Option prices: streamed." and chain["stream"]["streamed"] == 3
        await controller.stop()
        assert stream.halts == 1

    asyncio.run(body())
    plain = Controller(store=SettingsStore(tmp_path / "p.json"))
    plain.stream_step()  # no runtime: nothing to step
    assert plain.stream is None


def test_the_stream_reaches_nothing_on_the_alert_path_and_places_no_order() -> None:
    pkg = Path(__file__).resolve().parents[1] / "obscan"
    path = pkg / "feeds" / "optionstream.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    parent = {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level == 2
              and n.module}
    assert parent == {"calendar", "options", "timeutil"}, parent  # of the app: the calendar, the Quote, the clock
    assert _imports(path) == {"protowire", "kite", "socket", "upstox"}  # the feeds' decoders, not their code paths
    assert not any(isinstance(n, ast.Import) and any(a.name.startswith("obscan") for a in n.names)
                   for n in ast.walk(tree))
    assert "optionstream" not in _imports(pkg / "options.py")  # the desk sees it through a protocol only
    order = re.compile(r"/v\d/order/|/order/(place|modify|cancel)|/orders\b|place_order|modify_order|cancel_order")
    assert not order.search(path.read_text(encoding="utf-8"))  # market data only
