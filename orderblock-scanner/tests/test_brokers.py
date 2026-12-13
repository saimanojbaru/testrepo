"""Upstox and Kite adapters against synthetic wire data (no network)."""

import asyncio
import hashlib
import json
import struct
import threading
import time
import urllib.parse
from datetime import date, datetime, timedelta

import pytest

from obscan.feeds import kite, upstox, upstox_rest
from obscan.feeds import protowire as pw
from obscan.feeds.cache import HistoryCache
from obscan.feeds.socket import SocketRunner
from obscan.net import BrokerError, get_json
from obscan.timeutil import IST
from tests.fakes import FakeHttp, FakeSocket, gz_json, socket_factory
from tests.helpers import ts

RELIANCE_KEY = "NSE_EQ|INE002A01018"
MASTER = [
    {"segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": "RELIANCE", "instrument_key": RELIANCE_KEY},
    {"segment": "NSE_FO", "instrument_type": "FUT", "trading_symbol": "RELIANCE FUT", "instrument_key": "NSE_FO|1"},
]


def collect_stream(feed, count):
    async def run():
        agen = feed.stream()
        out = [await agen.__anext__() for _ in range(count)]
        await agen.aclose()
        await feed.close()
        return out

    return asyncio.run(run())


# ----- protowire -----------------------------------------------------------------------------
def test_protowire_round_trip_and_errors():
    buf = pw.enc_varint(1, 150) + pw.enc_double(2, 3.5) + pw.enc_bytes(3, "hi") + pw.enc_varint(4, -2)
    buf += struct.pack("<B", 5 << 3 | 5) + b"\x01\x02\x03\x04"  # a fixed32 field
    fields = pw.parse(buf)
    assert pw.first(fields, 1) == 150 and pw.double(fields, 2) == 3.5 and pw.string(fields, 3) == "hi"
    assert pw.int64(fields, 4) == -2 and fields[5] == [b"\x01\x02\x03\x04"]
    assert pw.first(fields, 9) is None and pw.double(fields, 1) is None and pw.int64(fields, 2) is None
    assert pw.message(fields, 1) is None and pw.string(fields, 1) is None
    for bad in (b"\x08", b"\x08\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff", b"\x1a\x05ab", b"\x0b"):
        with pytest.raises(ValueError):
            pw.parse(bad)


# ----- Upstox decoding -------------------------------------------------------------------------
def ltpc(ltp, ltt_ms=None):
    out = pw.enc_double(1, ltp)
    return out + (pw.enc_varint(2, ltt_ms) if ltt_ms else b"")


def entry(key, feed):
    return pw.enc_bytes(2, pw.enc_bytes(1, key) + pw.enc_bytes(2, feed))


def market_feed(ltp, ltt_ms, bid, ask, vtt, oi=0.0, atp=0.0):
    quote = pw.enc_double(2, bid) + pw.enc_double(4, ask)
    level = pw.enc_bytes(1, quote) + pw.enc_bytes(1, pw.enc_double(2, bid - 1) + pw.enc_double(4, ask + 1))
    market = pw.enc_bytes(1, ltpc(ltp, ltt_ms)) + pw.enc_bytes(2, level) + pw.enc_varint(6, vtt)
    if atp:
        market += pw.enc_double(5, atp)
    if oi:
        market += pw.enc_double(7, oi)
    return pw.enc_bytes(2, pw.enc_bytes(1, market))


def test_upstox_decode_frame_variants():
    now_ms = ts(4, 10, 0) * 1000
    frame = (
        pw.enc_varint(1, 1)
        + entry(RELIANCE_KEY, market_feed(1402.5, now_ms - 500, 1402.4, 1402.6, 98765, oi=12.0))
        + entry("NSE_INDEX|Nifty 50", pw.enc_bytes(2, pw.enc_bytes(2, pw.enc_bytes(1, ltpc(26000.0, now_ms)))))
        + entry("NSE_FO|9", pw.enc_bytes(1, ltpc(101.0)))  # ltpc-only, no trade time
        + entry("NSE_EQ|OTHER", pw.enc_bytes(1, ltpc(5.0)))  # not on our list
        + entry("NSE_FO|EMPTY", pw.enc_bytes(1, b""))  # no price
        + pw.enc_varint(3, now_ms + 2000)
    )
    names = {RELIANCE_KEY: "RELIANCE", "NSE_INDEX|Nifty 50": "Nifty 50", "NSE_FO|9": "OPT", "NSE_FO|EMPTY": "E"}
    ticks = {t.symbol: t for t in upstox.decode_frame(frame, names)}
    assert set(ticks) == {"RELIANCE", "Nifty 50", "OPT"}
    rel = ticks["RELIANCE"]
    assert (rel.ts, rel.price, rel.bid, rel.ask, rel.cum_volume, rel.oi) == (
        ts(4, 9, 59, 59), 1402.5, 1402.4, 1402.6, 98765.0, 12.0)
    assert ticks["Nifty 50"].ts == ts(4, 10, 0) and ticks["Nifty 50"].cum_volume is None
    assert ticks["OPT"].ts == ts(4, 10, 0, 2)  # falls back to the frame's currentTs
    # without currentTs the caller's clock is used
    lone = upstox.decode_frame(entry("NSE_FO|9", pw.enc_bytes(1, ltpc(1.0))), names, now_ms=now_ms)
    assert lone[0].ts == ts(4, 10, 0)


def test_upstox_ticks_carry_the_exchanges_average_traded_price():
    now_ms = ts(4, 10, 0) * 1000
    frame = (entry(RELIANCE_KEY, market_feed(1402.5, now_ms, 1402.4, 1402.6, 98765, atp=1398.75))
             + entry("NSE_INDEX|India VIX", pw.enc_bytes(2, pw.enc_bytes(2, pw.enc_bytes(1, ltpc(13.4, now_ms))))))
    ticks = {t.symbol: t for t in upstox.decode_frame(frame, {RELIANCE_KEY: "RELIANCE",
                                                               "NSE_INDEX|India VIX": "INDIAVIX"})}
    assert ticks["RELIANCE"].atp == 1398.75 and ticks["RELIANCE"].cum_volume == 98765.0
    assert ticks["INDIAVIX"].price == 13.4 and ticks["INDIAVIX"].atp is None  # an index trades no volume
    plain = upstox.decode_frame(entry(RELIANCE_KEY, market_feed(1402.5, now_ms, 1402.4, 1402.6, 5)),
                                {RELIANCE_KEY: "RELIANCE"})
    assert plain[0].atp is None  # absent: no figure rather than zero


def test_upstox_subscribe_message_is_json_bytes():
    msg = json.loads(upstox.subscribe_message(["A|1", "B|2"]))
    assert msg["method"] == "sub" and msg["data"] == {"mode": "full", "instrumentKeys": ["A|1", "B|2"]}
    assert len(msg["guid"]) == 32


# ----- Upstox REST -----------------------------------------------------------------------------
def candles(day: str, rows: list[tuple[str, float]]):
    return {"status": "success", "data": {"candles": [
        [f"{day}T{hhmm}:00+05:30", px, px + 1, px - 1, px + 0.5, 1000, 0] for hhmm, px in rows]}}


def test_resolve_instruments():
    http = FakeHttp({"NSE.json.gz": gz_json(MASTER)})
    assert upstox_rest.resolve_instruments(http, ["reliance", "NSE_INDEX|Nifty 50", "NSE_FO|12345"]) == {
        "RELIANCE": RELIANCE_KEY, "NIFTY": "NSE_INDEX|Nifty 50", "12345": "NSE_FO|12345"}
    assert upstox_rest.resolve_instruments(FakeHttp(), ["NSE_FO|1|x"]) == {"1|x": "NSE_FO|1|x"}
    # Index names need no instrument master download, on either exchange.
    assert upstox_rest.resolve_instruments(FakeHttp(), ["sensex", "BANKEX", "midcpnifty"]) == {
        "SENSEX": "BSE_INDEX|SENSEX", "BANKEX": "BSE_INDEX|BANKEX", "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT"}
    with pytest.raises(BrokerError, match="TMPV"):
        upstox_rest.resolve_instruments(http, ["TATAMOTORS"])
    # India VIX rides along as a context instrument: its index key, no master download.
    assert upstox_rest.resolve_instruments(FakeHttp(), ["NIFTY"], optional=["INDIAVIX"]) == {
        "INDIAVIX": "NSE_INDEX|India VIX", "NIFTY": "NSE_INDEX|Nifty 50"}


def test_fetch_history_chunks_filters_and_dedupes():
    def answer(url, _data):
        to_day = url.split("/minutes/1/")[1].split("/")[0]
        return candles(to_day, [("09:15", 100.0), ("09:16", 101.0), ("15:35", 99.0)])

    http = FakeHttp({"/v3/historical-candle/": answer})
    bars = upstox_rest.fetch_history(http, "RELIANCE", RELIANCE_KEY, date(2026, 10, 1), date(2026, 11, 30))
    assert len(http.calls) == 3  # 61 days in 28-day chunks
    assert all("NSE_EQ%7CINE002A01018" in c[1] for c in http.calls)
    assert len(bars) == 6 and bars == sorted(bars, key=lambda b: b.start)  # post-close rows dropped
    with pytest.raises(ValueError):
        upstox_rest.fetch_history(http, "X", "K", date(2026, 2, 1), date(2026, 1, 1))
    with pytest.raises(BrokerError):
        upstox_rest.fetch_history(FakeHttp({"historical": {"status": "error"}}), "X", "K",
                                  date(2026, 1, 1), date(2026, 1, 2))
    with pytest.raises(BrokerError):
        upstox_rest.fetch_intraday(FakeHttp({"intraday": {"status": "error"}}), "X", "K", "tok")


def test_upstox_login_url_and_code_exchange():
    url = upstox_rest.login_url("my-key", "https://127.0.0.1/cb")
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert query == {"response_type": ["code"], "client_id": ["my-key"], "redirect_uri": ["https://127.0.0.1/cb"]}
    http = FakeHttp({"/login/authorization/token": {"access_token": "tok-1"}})
    assert upstox_rest.exchange_code(http, "k", "s", "https://127.0.0.1/cb", "abc") == "tok-1"
    assert http.calls[0][2]["grant_type"] == "authorization_code" and http.calls[0][2]["code"] == "abc"
    with pytest.raises(BrokerError, match="did not return"):
        upstox_rest.exchange_code(FakeHttp({"token": {"errors": ["bad code"]}}), "k", "s", "r", "c")


# ----- Upstox feed -----------------------------------------------------------------------------
def test_upstox_feed_history_and_stream():
    now = ts(4, 10, 0, 30)  # 2026-01-05 10:00:30 IST
    http = FakeHttp({
        "NSE.json.gz": gz_json(MASTER),
        "/intraday/": candles("2026-01-05", [("09:15", 100.0), ("09:59", 101.0), ("10:00", 102.0)]),
        "/v3/historical-candle/": candles("2026-01-02", [("09:15", 98.0), ("15:29", 99.0)]),
    })
    frame = entry(RELIANCE_KEY, market_feed(1402.5, now * 1000, 1402.4, 1402.6, 5000))
    feed = upstox.UpstoxFeed("tok", ["RELIANCE"], warmup_days=2, http=http,
                             ws_factory=socket_factory([frame]), clock=lambda: now)
    assert feed.symbols == ["RELIANCE"] and feed.last_error is None and not feed.connected
    history = asyncio.run(feed.history())
    starts = [b.start for b in history]
    assert ts(4, 10, 0) not in starts and ts(4, 9, 59) in starts  # forming minute dropped
    assert starts == sorted(starts) and len(history) == 4
    assert all(c[3].get("Authorization") == "Bearer tok" for c in http.calls if "historical" in c[1])

    FakeSocket.instances.clear()
    (tick,) = collect_stream(feed, 1)
    assert tick.symbol == "RELIANCE" and tick.price == 1402.5 and tick.cum_volume == 5000.0
    sock = FakeSocket.instances[-1]
    assert sock.url == upstox.FEED_URL and sock.header == {"Authorization": "Bearer tok"}
    payload, opcode = sock.sent[0]
    assert opcode == upstox.OPCODE_BINARY and json.loads(payload)["data"]["instrumentKeys"] == [RELIANCE_KEY]


def test_upstox_feed_validation():
    with pytest.raises(ValueError, match="log in"):
        upstox.UpstoxFeed("", ["RELIANCE"])
    with pytest.raises(ValueError, match="symbols"):
        upstox.UpstoxFeed("tok", [])
    assert upstox.UpstoxFeed("tok", ["NSE_INDEX|Nifty 50", "sbin"]).symbols == ["Nifty 50", "SBIN"]


# ----- Kite binary -----------------------------------------------------------------------------
def kite_full_packet(token, ltp_paise, volume, bid_paise, ask_paise, ts_epoch, oi=0):
    head = struct.pack(">IIIIIIIIIIIIIIII", token, ltp_paise, 10, ltp_paise, volume, 5, 6,
                       ltp_paise, ltp_paise, ltp_paise, ltp_paise, ts_epoch - 1, oi, 0, 0, ts_epoch)
    depth = b"".join(struct.pack(">IIHH", 10, p, 1, 0) for p in [bid_paise] * 5 + [ask_paise] * 5)
    packet = head + depth
    assert len(packet) == 184
    return packet


def frame_of(*packets):
    return struct.pack(">H", len(packets)) + b"".join(struct.pack(">H", len(p)) + p for p in packets)


def test_kite_parse_packets():
    t = ts(4, 10, 0)
    full = kite_full_packet(738561, 140250, 123456, 140240, 140260, t, oi=0)
    ltp_only = struct.pack(">II", 408065, 150000)
    quote = struct.pack(">IIIIIIIIIII", 2953217, 380000, 1, 1, 777, 0, 0, 0, 0, 0, 0)
    index = struct.pack(">IIIIIIII", 256265, 2600000, 0, 0, 0, 0, 0, t)
    cds = struct.pack(">II", (1 << 8) | 3, 832500000)
    names = {738561: "RELIANCE", 408065: "INFY", 2953217: "TCS", 256265: "NIFTY", (1 << 8) | 3: "USDINR"}
    ticks = {x.symbol: x for x in kite.decode_frame(frame_of(full, ltp_only, quote, index, cds), names, now=t + 5)}
    rel = ticks["RELIANCE"]
    assert (rel.ts, rel.price, rel.cum_volume, rel.bid, rel.ask, rel.oi) == (t, 1402.5, 123456.0, 1402.4, 1402.6, None)
    assert ticks["INFY"].price == 1500.0 and ticks["INFY"].ts == t + 5 and ticks["INFY"].cum_volume is None
    assert ticks["TCS"].cum_volume == 777.0 and ticks["TCS"].bid is None
    assert ticks["NIFTY"].price == 26000.0 and ticks["NIFTY"].ts == t
    assert ticks["USDINR"].price == pytest.approx(83.25)
    assert kite.decode_frame(b"\x00", names) == []  # heartbeat
    assert kite.parse_packet(b"\x00\x01") is None
    for bad in (struct.pack(">H", 2) + struct.pack(">H", 8) + ltp_only, struct.pack(">HH", 1, 20) + ltp_only):
        with pytest.raises(ValueError):
            kite.split_frame(bad)


def test_kite_packets_carry_the_average_traded_price():
    t = ts(4, 10, 0)
    full = bytearray(kite_full_packet(738561, 140250, 123456, 140240, 140260, t))
    struct.pack_into(">I", full, 12, 140125)  # average traded price, paise
    quote = struct.pack(">IIIIIIIIIII", 2953217, 380000, 1, 379050, 777, 0, 0, 0, 0, 0, 0)
    vix = struct.pack(">IIIIIIII", 264969, 1340, 0, 0, 0, 1310, 0, t)  # index packet: ltp, ..., close at 20
    names = {738561: "RELIANCE", 2953217: "TCS", 264969: "INDIAVIX"}
    ticks = {x.symbol: x for x in kite.decode_frame(frame_of(bytes(full), quote, vix), names, now=t)}
    assert ticks["RELIANCE"].atp == 1401.25 and ticks["TCS"].atp == 3790.5
    assert ticks["INDIAVIX"].price == 13.4 and ticks["INDIAVIX"].prev_close == 13.1 and ticks["INDIAVIX"].atp is None


def test_kite_rest_helpers():
    assert kite.login_url("key1") == "https://kite.zerodha.com/connect/login?api_key=key1&v=3"
    http = FakeHttp({"/session/token": {"status": "success", "data": {"access_token": "acc"}}})
    assert kite.exchange_request_token(http, "k", "s", "req") == "acc"
    form = http.calls[0][2]
    assert form["checksum"] == hashlib.sha256(b"kreqs").hexdigest() and "api_secret" not in form
    with pytest.raises(BrokerError):
        kite.exchange_request_token(FakeHttp({"/session/token": {"status": "error", "message": "bad"}}),
                                    "k", "s", "r")
    assert kite.instrument_name("reliance") == ("NSE:RELIANCE", "RELIANCE")
    assert kite.instrument_name("NFO:NIFTY26DECFUT") == ("NFO:NIFTY26DECFUT", "NIFTY26DECFUT")
    assert kite.instrument_name("INDIAVIX") == ("NSE:INDIA VIX", "INDIAVIX")
    csv_text = (b"instrument_token,exchange_token,tradingsymbol,name\n738561,2885,RELIANCE,RELIANCE\n"
                b"264969,1035,INDIA VIX,INDIA VIX\n")
    tokens = kite.resolve_tokens(FakeHttp({"/instruments/NSE": csv_text}), "k", "t", ["RELIANCE"], ["INDIAVIX"])
    assert tokens == {"INDIAVIX": 264969, "RELIANCE": 738561}


KITE_CSV = (b"instrument_token,exchange_token,tradingsymbol,name\n738561,2885,RELIANCE,RELIANCE INDUSTRIES\n")


def kite_candles(url, _data):
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    day = query["from"][0][:10]
    return {"status": "success", "data": {"candles": [
        [f"{day}T09:15:00+0530", 100, 101, 99, 100.5, 1000], [f"{day}T15:31:00+0530", 1, 1, 1, 1, 0]]}}


def test_kite_feed_history_and_stream():
    now = ts(4, 10, 0, 30)
    http = FakeHttp({"/instruments/historical/": kite_candles, "/instruments/NSE": KITE_CSV})
    frame = frame_of(kite_full_packet(738561, 140250, 99, 140240, 140260, now))
    feed = kite.KiteFeed("key", "acc", ["RELIANCE"], warmup_days=1, http=http,
                         ws_factory=socket_factory([b"\x00", frame]), clock=lambda: now)
    history = asyncio.run(feed.history())
    assert [b.symbol for b in history] == ["RELIANCE"]  # one chunk, post-close row dropped
    assert http.calls[0][3]["Authorization"] == "token key:acc"
    FakeSocket.instances.clear()
    (tick,) = collect_stream(feed, 1)
    assert tick.symbol == "RELIANCE" and tick.price == 1402.5
    sock = FakeSocket.instances[-1]
    assert "api_key=key" in sock.url and "access_token=acc" in sock.url
    assert [json.loads(m)["a"] for m, _ in sock.sent] == ["subscribe", "mode"]
    assert json.loads(sock.sent[1][0])["v"] == ["full", [738561]]


def test_kite_feed_validation_and_errors():
    with pytest.raises(ValueError, match="log in"):
        kite.KiteFeed("", "", ["X"])
    with pytest.raises(ValueError, match="symbols"):
        kite.KiteFeed("k", "t", [])
    feed = kite.KiteFeed("k", "t", ["NOPE"], http=FakeHttp({"/instruments/NSE": KITE_CSV}))
    with pytest.raises(BrokerError, match="unknown Kite instruments"):
        asyncio.run(feed.history())
    bad = FakeHttp({"/instruments/historical/": {"status": "error", "message": "TokenException"}})
    with pytest.raises(BrokerError, match="TokenException"):
        kite.fetch_history(bad, "k", "t", "X", 1, datetime(2026, 1, 1, tzinfo=IST), datetime(2026, 1, 2, tzinfo=IST))


# ----- socket runner ---------------------------------------------------------------------------
def test_socket_runner_reconnects_and_reports_errors():
    attempts = []

    def connect():
        attempts.append(1)
        if len(attempts) == 1:
            raise BrokerError("network down")
        return "wss://x", {}

    def factory(url, header, on_open, on_message, on_error, on_close):
        sock = FakeSocket(url, header, on_open, on_message, on_error, on_close,
                          [b"bad", '{"type": "error", "data": "TokenException"}', "hello", b"ok"])
        return sock

    def parse(frame):
        if frame == b"bad":
            raise ValueError("garbage")
        return []

    runner = SocketRunner("t", connect, lambda ws: None, parse, factory)
    runner._backoff = 0.01
    loop = asyncio.new_event_loop()
    runner.start(loop, asyncio.Queue())
    deadline = time.time() + 5
    while runner.last_error != "TokenException" and time.time() < deadline:
        time.sleep(0.01)
    assert len(attempts) == 2 and runner.connected and runner.last_error == "TokenException"
    runner.stop()
    assert not runner.connected
    loop.close()


def test_socket_runner_stop_before_start_and_error_callback():
    runner = SocketRunner("t", lambda: ("u", {}), lambda ws: None, lambda b: [], socket_factory([]))
    runner.stop()  # nothing started: no error
    errors = threading.Event()

    def factory(url, header, on_open, on_message, on_error, on_close):
        on_error(None, "boom")
        errors.set()
        return FakeSocket(url, header, on_open, on_message, on_error, on_close)

    runner = SocketRunner("t", lambda: ("u", {}), lambda ws: None, lambda b: [], factory)
    runner.start(asyncio.new_event_loop(), asyncio.Queue())
    assert errors.wait(2)
    runner.stop()
    assert runner.last_error is None  # cleared by the successful open that followed


# ----- net helpers -----------------------------------------------------------------------------
def test_get_json_rejects_non_json():
    with pytest.raises(BrokerError, match="non-JSON"):
        get_json(FakeHttp({"x": b"<html>"}), "https://x/y?secret=1")


def test_urllib_http_against_local_server():
    import gzip
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from obscan.net import UrllibHttp

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _reply(self, code, body, gz=False):
            data = gzip.compress(body) if gz else body
            self.send_response(code)
            if gz:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/limited":  # rate-limited once, then fine
                hits["limited"] = hits.get("limited", 0) + 1
                if hits["limited"] == 1:
                    self.send_response(429)
                    self.send_header("Retry-After", "2")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._reply(200, b'{"ok": true}')
                return
            route = self.path.split("?")[0]
            hits[route] = hits.get(route, 0) + 1
            routes = {"/ok": (200, b'{"a": 1}', True),
                      "/upstox-err": (401, b'{"errors": [{"message": "Invalid token"}]}', False),
                      "/kite-err": (403, b'{"status": "error", "message": "TokenException"}', True),
                      "/html": (500, b"<html>oops</html>", False), "/slow": (200, b"{}", False)}
            if self.path == "/slow":
                time.sleep(1)
            self._reply(*routes[self.path.split('?')[0]])

        def do_POST(self):
            length = int(self.headers["Content-Length"])
            self._reply(200, json.dumps({"got": self.rfile.read(length).decode(),
                                         "type": self.headers["Content-Type"]}).encode())

    hits: dict[str, int] = {}
    sleeps: list[float] = []
    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    http = UrllibHttp(timeout=5, sleep=sleeps.append)
    try:
        assert get_json(http, f"{base}/limited") == {"ok": True} and sleeps == [2.0]  # honours Retry-After
        assert get_json(http, f"{base}/ok") == {"a": 1}
        with pytest.raises(BrokerError, match="HTTP 401: Invalid token"):
            http.get(f"{base}/upstox-err?token=secret")
        with pytest.raises(BrokerError, match="TokenException") as info:
            http.get(f"{base}/kite-err")
        assert "secret" not in str(info.value)
        with pytest.raises(BrokerError, match="HTTP 500"):
            http.get(f"{base}/html")
        assert hits["/html"] == 3 and sleeps[-2:] == [0.5, 1.5]  # a 5xx is tried three times
        assert hits["/upstox-err"] == 1  # a 401 is not retried
        echoed = json.loads(http.post(f"{base}/p", {"a": "1 2"}))
        assert echoed == {"got": "a=1+2", "type": "application/x-www-form-urlencoded"}
        assert json.loads(http.post(f"{base}/p", b"raw"))["got"] == "raw"
        with pytest.raises(BrokerError, match="did not answer"):
            UrllibHttp(timeout=0.3, sleep=lambda _s: None).get(f"{base}/slow")
    finally:
        server.shutdown()
        server.server_close()
    with pytest.raises(BrokerError, match="cannot reach"):
        UrllibHttp(timeout=2, sleep=lambda _s: None).get(f"http://127.0.0.1:{server.server_port}/gone")


# ----- warm-up history cache -------------------------------------------------------------------
def test_upstox_restart_reads_finished_days_from_the_cache(tmp_path):
    now = ts(4, 10, 0, 30)
    routes = {"NSE.json.gz": gz_json(MASTER),
              "/intraday/": candles("2026-01-05", [("09:15", 100.0), ("09:59", 101.0)]),
              "/v3/historical-candle/": candles("2026-01-02", [("09:15", 98.0), ("15:29", 99.0)])}

    def history(http):
        feed = upstox.UpstoxFeed("tok", ["RELIANCE"], warmup_days=2, http=http, clock=lambda: now,
                                 cache=HistoryCache(tmp_path, "upstox", clock=lambda: now))
        return asyncio.run(feed.history()), feed.history_cache

    cold_http, warm_http = FakeHttp(routes), FakeHttp(routes)
    cold, cache = history(cold_http)
    warm, warm_cache = history(warm_http)
    assert warm == cold and len(cold) == 4
    past_calls = [c for c in warm_http.calls if "historical-candle" in c[1] and "/intraday/" not in c[1]]
    assert not past_calls and [c for c in warm_http.calls if "/intraday/" in c[1]]  # only today was asked for
    assert cache.stats() == {"hits": 0, "misses": 1} and warm_cache.stats() == {"hits": 1, "misses": 0}


def kite_every_day(url, _data):
    """A 09:15 candle for every day from ``from`` to ``to``, like the real endpoint."""
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    first, last = (datetime.strptime(query[k][0], "%Y-%m-%d %H:%M:%S").date() for k in ("from", "to"))
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    return {"status": "success", "data": {"candles": [[f"{d}T09:15:00+0530", 100, 101, 99, 100.5, 1000]
                                                      for d in days]}}


def test_kite_restart_asks_only_for_today(tmp_path):
    now = ts(4, 10, 0, 30)

    def history(http):
        feed = kite.KiteFeed("key", "acc", ["RELIANCE"], warmup_days=3, http=http, clock=lambda: now,
                             cache=HistoryCache(tmp_path, "kite", clock=lambda: now))
        return asyncio.run(feed.history())

    cold_http = FakeHttp({"/instruments/historical/": kite_every_day, "/instruments/NSE": KITE_CSV})
    warm_http = FakeHttp({"/instruments/historical/": kite_every_day, "/instruments/NSE": KITE_CSV})
    cold = history(cold_http)
    warm = history(warm_http)
    asked = [urllib.parse.parse_qs(urllib.parse.urlsplit(c[1]).query) for c in warm_http.calls
             if "/historical/" in c[1]]
    assert [q["from"][0] for q in asked] == ["2026-01-05 00:00:00"]
    assert [b.start for b in warm] == [b.start for b in cold] and cold[-1].start == ts(4, 9, 15)
