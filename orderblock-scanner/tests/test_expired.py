"""The expired option history tool (0.25.0): read-only Upstox expired-instruments, saved as zipped CSVs."""

import asyncio
import json
import os
import re
import urllib.error
import zipfile
from datetime import date, datetime
from pathlib import Path

import pytest

from obscan import expired, expireddesk, mobile
from obscan.controller import ApiError, Controller
from obscan.expired import (
    API,
    HEADER,
    SETS,
    Contract,
    Target,
    candles_url,
    contract_rows,
    contracts_url,
    expiries_url,
    month_chunks,
    monthly_expiries,
    months_back,
    pack,
    parse_candles,
    parse_contracts,
    parse_expiries,
    targets_for,
    window,
)
from obscan.expireddesk import BACKOFF_SEC, ExpiredDesk, Pacer, blocked_until, failure
from obscan.net import BrokerError, UrllibHttp
from obscan.settings import Settings, SettingsStore
from obscan.timeutil import IST

D = date.fromisoformat


def ist(y, mo, d, h=0, mi=0, s=0) -> float:
    return datetime(y, mo, d, h, mi, s, tzinfo=IST).timestamp()


def http_error(code: int) -> BrokerError:
    try:
        raise BrokerError(f"HTTP {code}") from urllib.error.HTTPError("https://x", code, "x", None, None)
    except BrokerError as exc:
        return exc


# ----- windows and choices ---------------------------------------------------------------------
def test_a_contract_is_fetched_from_three_months_before_expiry_and_set_a_not_before_1_july():
    assert window(D("2026-07-07"), D("2026-07-01")) == (D("2026-07-01"), D("2026-07-07"))
    assert window(D("2026-09-29"), D("2026-07-01")) == (D("2026-07-01"), D("2026-09-29"))
    assert window(D("2026-05-26"), None) == (D("2026-02-26"), D("2026-05-26"))
    assert months_back(D("2026-05-31"), 3) == D("2026-02-28")
    assert months_back(D("2024-01-31"), 3) == D("2023-10-31")


def test_one_request_per_contract_per_calendar_month():
    assert month_chunks(D("2026-07-01"), D("2026-09-29")) == [
        (D("2026-07-01"), D("2026-07-31")), (D("2026-08-01"), D("2026-08-31")), (D("2026-09-01"), D("2026-09-29"))]
    assert month_chunks(D("2025-12-15"), D("2026-01-02")) == [(D("2025-12-15"), D("2025-12-31")),
                                                              (D("2026-01-01"), D("2026-01-02"))]
    assert month_chunks(D("2026-07-07"), D("2026-07-07")) == [(D("2026-07-07"), D("2026-07-07"))]


def test_set_a_keeps_jul_to_sep_2026_expiries_of_both_indices():
    listed = [D(d) for d in ("2026-06-30", "2026-07-07", "2026-07-28", "2026-09-29", "2026-10-06")]
    targets = targets_for(SETS["A"], "NIFTY", listed)
    assert [t.expiry for t in targets] == [D("2026-07-07"), D("2026-07-28"), D("2026-09-29")]
    assert {t.start for t in targets} == {D("2026-07-01")}
    assert [len(t.chunks()) for t in targets] == [1, 1, 3]
    assert targets[0].name == "NIFTY_2026-07-07" and targets[0].label() == "NIFTY options expiring 07 Jul 2026"
    assert SETS["A"].unds == ("NIFTY", "BANKNIFTY")


def test_set_b_futures_are_the_monthly_expiries_before_june_and_weeklies_exclude_the_months_last():
    nifty = [D(d) for d in ("2026-04-21", "2026-04-28", "2026-05-19", "2026-05-26", "2026-06-30")]
    futures = targets_for(SETS["futures"], "NIFTY", nifty)
    assert [t.expiry for t in futures] == [D("2026-04-28"), D("2026-05-26")]
    assert futures[0].name == "NIFTYFUT_2026-04-28" and futures[0].kind == "future"
    assert futures[0].start == D("2026-01-28")
    bank = [D(d) for d in ("2024-01-03", "2024-01-10", "2024-01-25", "2024-02-07", "2024-02-29", "2024-03-06")]
    assert monthly_expiries(bank) == {D("2024-01-25"), D("2024-02-29"), D("2024-03-06")}
    weeklies = targets_for(SETS["bnweekly"], "BANKNIFTY", bank)
    assert [t.expiry for t in weeklies] == [D("2024-01-03"), D("2024-01-10"), D("2024-02-07")]


# ----- the three calls ---------------------------------------------------------------------------
def test_urls_are_only_the_three_expired_instruments_gets():
    assert expiries_url("NIFTY") == f"{API}/expiries?instrument_key=NSE_INDEX%7CNifty%2050"
    assert contracts_url("option", "BANKNIFTY", D("2026-07-28")) == (
        f"{API}/option/contract?instrument_key=NSE_INDEX%7CNifty%20Bank&expiry_date=2026-07-28")
    assert contracts_url("future", "NIFTY", D("2026-05-26")).startswith(f"{API}/future/contract?")
    assert candles_url("NSE_FO|47983|17-04-2025", D("2025-03-01"), D("2025-03-31")) == (
        f"{API}/historical-candle/NSE_FO%7C47983%7C17-04-2025/1minute/2025-03-31/2025-03-01")
    assert API == "https://api.upstox.com/v2/expired-instruments"
    with pytest.raises(ValueError):
        contracts_url("order", "NIFTY", D("2026-07-07"))


def test_no_order_portfolio_or_funds_endpoint_and_no_live_feed_in_the_tool():
    for module in (expired, expireddesk):
        src = Path(module.__file__).read_text()
        assert not re.search(r"/v2/(order|portfolio|user|charges|margins)", src)
        assert "feeds" not in src and "runtime" not in src and "OptionStream" not in src
        assert ".post(" not in src


CONTRACTS = {"status": "success", "data": [
    {"name": "NIFTY", "expiry": "2025-04-17", "instrument_key": "NSE_FO|47983|17-04-2025",
     "trading_symbol": "NIFTY 20400 PE 17 APR 25", "lot_size": 75, "instrument_type": "PE", "strike_price": 20400},
    {"name": "NIFTY", "expiry": "2025-04-17", "instrument_key": "NSE_FO|47982|17-04-2025",
     "trading_symbol": "NIFTY 20400 CE 17 APR 25", "lot_size": 75, "instrument_type": "CE", "strike_price": 20400},
    {"name": "NIFTY", "expiry": "2025-04-24", "instrument_key": "NSE_FO|54452|24-04-2025",
     "trading_symbol": "NIFTY FUT 24 APR 25", "lot_size": 75, "instrument_type": "FUT"}]}


def test_contracts_and_candles_are_read_from_upstoxs_documented_answers():
    options = parse_contracts(CONTRACTS, "option")
    assert [(c.strike, c.option_type, c.lot_size) for c in options] == [(20400.0, "CE", 75), (20400.0, "PE", 75)]
    futures = parse_contracts(CONTRACTS, "future")
    assert futures == [Contract("NSE_FO|54452|24-04-2025", None, "", 75, "NIFTY FUT 24 APR 25")]
    candles = {"status": "success", "data": {"candles": [["2022-11-30T00:00:00+05:30", 125.35, 126.8, 122.1,
                                                          123.45, 1542678, 184632], ["bad"]]}}
    assert parse_candles(candles) == [["2022-11-30T00:00:00+05:30", 125.35, 126.8, 122.1, 123.45, 1542678, 184632]]
    assert parse_expiries({"data": ["2026-07-14", "2026-07-07", "junk", "2026-07-07"]}) == [D("2026-07-07"),
                                                                                             D("2026-07-14")]
    with pytest.raises(ValueError):
        parse_candles({"status": "error"})


def test_csv_rows_are_oldest_first_with_the_ist_offset_and_the_contracts_details():
    target = Target("A", "NIFTY", "option", D("2026-07-07"), D("2026-07-01"))
    contract = Contract("NSE_FO|1|07-07-2026", 24500.0, "CE", 65, "NIFTY 24500 CE 07 JUL 26")
    body, rows = contract_rows(target, contract, [
        ["2026-07-01T09:16:00+05:30", 101.5, 103.0, 100.0, 102.25, 1200, 5000],
        ["2026-07-01T03:45:00Z", 100.0, 102.0, 99.5, 101.5, 900, 4800]])
    assert rows == 2
    lines = body.decode().splitlines()
    assert lines[0] == ("2026-07-01,2026-07-01T09:15:00+05:30,NIFTY,2026-07-07,24500,CE,100,102,99.5,101.5,900,4800,"
                        "NSE_FO|1|07-07-2026,65")
    assert lines[1].startswith("2026-07-01,2026-07-01T09:16:00+05:30,")
    future = Target("futures", "BANKNIFTY", "future", D("2026-05-26"), D("2026-02-26"))
    body, _ = contract_rows(future, Contract("NSE_FO|9|26-05-2026", None, "", 30, ""),
                            [["2026-03-02T09:15:00+05:30", 50000.0, 50010.0, 49990.0, 50005.0, 30, 100]])
    assert body.decode().split(",")[2:6] == ["BANKNIFTY", "2026-05-26", "", ""]
    assert HEADER.strip().split(",") == ["date", "timestamp", "underlying", "expiry", "strike", "option_type", "open",
                                         "high", "low", "close", "volume", "oi", "instrument_key", "lot_size"]


def _zip_csv(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        assert names == [path.name.replace(".zip", ".csv")]
        return zf.read(names[0]).decode()


def test_zips_stay_under_the_cap_hold_one_csv_each_and_never_split_a_contract(tmp_path):
    bodies = [(os.urandom(60_000).hex() + f"\r\nend-{i}\r\n").encode() for i in range(20)]
    cap = 1_000_000
    paths = pack("NIFTY_2026-07-07", bodies, tmp_path, cap=cap)
    assert len(paths) > 1
    assert [p.name for p in paths] == [f"NIFTY_2026-07-07_p{n:02d}.zip" for n in range(1, len(paths) + 1)]
    text = ""
    for path in paths:
        assert path.stat().st_size <= cap
        csv_text = _zip_csv(path)
        assert csv_text.startswith(HEADER)
        text += csv_text[len(HEADER):]
    assert text == b"".join(bodies).decode()  # every contract whole, in order, once
    assert not list(tmp_path.glob("*.tmp"))
    assert pack("X_2026-07-07", [b"", b""], tmp_path / "none") == []
    test = pack("NIFTY_2026-07-07", [b"a,b\r\n"], tmp_path, suffix="test")
    assert [p.name for p in test] == ["NIFTY_2026-07-07_test.zip"]


def test_the_cap_is_24_mb():
    assert expired.MAX_ZIP_BYTES == 24_000_000 < 24 * 1024 * 1024


# ----- pacing, hours, failures ---------------------------------------------------------------------
def test_pacer_keeps_one_a_second_and_a_cap_per_span():
    p = Pacer(gap=1.0, cap=3, span=10.0)
    assert p.wait(0.0) == 0.0
    p.note(0.0)
    assert p.wait(0.5) == 0.5
    p.note(1.0)
    p.note(2.0)
    assert p.wait(2.5) == pytest.approx(7.5)  # three in ten seconds: wait for the first to age out
    assert p.wait(10.0) == 0.0
    assert expireddesk.MAX_IN_SPAN <= 2000 * 0.75 and expireddesk.MIN_GAP_SEC >= 1.0


def test_it_never_runs_from_0900_to_1531_on_a_trading_day():
    tue = ist(2026, 12, 29, 10, 0)
    assert blocked_until(tue) == ist(2026, 12, 29, 15, 31)
    assert blocked_until(ist(2026, 12, 29, 9, 0)) == ist(2026, 12, 29, 15, 31)
    assert blocked_until(ist(2026, 12, 29, 15, 30, 59)) is not None
    assert blocked_until(ist(2026, 12, 29, 8, 59, 59)) is None
    assert blocked_until(ist(2026, 12, 29, 15, 31)) is None
    assert blocked_until(ist(2027, 1, 2, 12, 0)) is None   # a Saturday
    assert blocked_until(ist(2026, 12, 25, 12, 0)) is None  # Christmas, an exchange holiday


def test_failures_are_sorted_into_login_plan_retry_and_skip():
    assert failure(http_error(401)) == "login"
    assert failure(http_error(403)) == "plan"
    assert failure(http_error(429)) == failure(http_error(503)) == "retry"
    assert failure(http_error(400)) == "skip"
    try:
        raise BrokerError("no answer") from urllib.error.URLError("down")
    except BrokerError as exc:
        assert failure(exc) == "retry"


def test_the_tools_http_client_makes_one_attempt_so_the_job_backs_off_itself(monkeypatch):
    calls = []

    def send(self, req):
        calls.append(req.full_url)
        raise http_error(429)

    monkeypatch.setattr(UrllibHttp, "_send", send)
    with pytest.raises(BrokerError):
        UrllibHttp(retry_waits=(), sleep=lambda s: None).get("https://api.upstox.com/v2/expired-instruments/x")
    assert len(calls) == 1


# ----- the job ---------------------------------------------------------------------------------------
NIFTY_EXPIRIES = ["2026-06-30", "2026-07-07", "2026-07-14", "2026-08-25", "2026-10-06"]
STRIKES = {"2026-07-07": (24400, 24500, 24600), "2026-07-14": (24500,), "2026-08-25": (24300, 24500, 24700)}


class FakeUpstox:
    """A small made-up exchange behind the three calls; records every call. ``fail`` answers errors first."""

    def __init__(self, clock, fail=None, on_call=None, nifty=None, strikes=None, raw=None, candles=True):
        self.clock = clock
        self.calls: list[tuple[str, dict, float]] = []
        self.fail = fail or {}
        self.on_call = on_call
        self.nifty = NIFTY_EXPIRIES if nifty is None else nifty
        self.strikes = STRIKES if strikes is None else strikes
        self.raw = raw or {}
        self.candles = candles

    def get(self, url, headers=None):
        self.calls.append((url, dict(headers or {}), self.clock.t))
        if self.on_call is not None:
            self.on_call(self, url)
        for key, codes in self.fail.items():
            if key in url and codes:
                raise http_error(codes.pop(0))
        for key, body in self.raw.items():
            if key in url:
                return body
        path = url[len(API):]
        if path.startswith("/expiries"):
            days = self.nifty if "Nifty%2050" in url else ["2026-07-28"]
            return json.dumps({"status": "success", "data": days}).encode()
        if path.startswith("/option/contract"):
            expiry = url.rsplit("=", 1)[1]
            und = "NIFTY" if "Nifty%2050" in url else "BANKNIFTY"
            strikes = self.strikes.get(expiry, ()) if und == "NIFTY" else (52000,)
            rows = [{"instrument_key": f"NSE_FO|{und}{k}{t}|{expiry}", "instrument_type": t, "strike_price": k,
                     "lot_size": 65 if und == "NIFTY" else 30, "trading_symbol": f"{und} {k} {t}"}
                    for k in strikes for t in ("CE", "PE")]
            return json.dumps({"status": "success", "data": rows}).encode()
        if path.startswith("/historical-candle/"):
            frm = path.rsplit("/", 1)[1]
            candles = [[f"{frm}T09:1{m}:00+05:30", 100 + m, 101 + m, 99 + m, 100.5 + m, 10 * m, 500] for m in (7, 6, 5)]
            data = candles if self.candles else []
            return json.dumps({"status": "success", "data": {"candles": data}}).encode()
        raise AssertionError(f"unexpected call {url}")

    def post(self, url, data, headers=None):
        raise AssertionError("the tool never posts")

    def urls(self, part):
        return [u for u, _, _ in self.calls if part in u]


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def make_desk(tmp_path, t=None, saver=None, token_at=None, real_sleep=False, **fake):
    clock = Clock(t if t is not None else ist(2026, 12, 28, 20, 0))
    store = SettingsStore(tmp_path / "settings.json")
    store.save(Settings().with_auth("upstox", api_key="k", access_token="tok",
                                    token_time=int(token_at or ist(2026, 12, 28, 8, 40))))
    http = FakeUpstox(clock, **fake)
    naps = []

    async def sleep(seconds):
        naps.append(seconds)
        clock.t += seconds
        await asyncio.sleep(0)

    desk = ExpiredDesk(tmp_path / "expired", store, http=http, clock=clock, saver=saver,
                       sleep=None if real_sleep else sleep)
    return desk, http, clock, store, naps


def run(coro):
    return asyncio.run(coro)


async def finish(desk, action):
    action()
    await desk._task


def tested(tmp_path, **kw):
    """A desk whose Test (1 contract) has passed."""
    made = make_desk(tmp_path, **kw)
    run(finish(made[0], made[0].start_test))
    assert made[0].state["test"]["status"] == "passed"
    return made


def test_test_one_contract_checks_the_whole_chain_and_saves_a_test_zip(tmp_path):
    desk, http, clock, _, _ = tested(tmp_path)
    test = desk.state["test"]
    assert test["rows"] == 6 and test["contracts"] == 6
    assert test["target"] == "NIFTY options expiring 25 Aug 2026" and test["contract"] == "NIFTY 24500 CE"
    assert test["first"] == "2026-07-01T09:15:00+05:30" and test["last"] == "2026-08-01T09:17:00+05:30"
    csv_text = _zip_csv(tmp_path / "expired" / "out" / "NIFTY_2026-08-25_test.zip")
    assert csv_text.splitlines()[1].startswith("2026-07-01,2026-07-01T09:15:00+05:30,NIFTY,2026-08-25,24500,CE,")
    assert all(u.startswith(API + "/") for u, _, _ in http.calls)
    assert {h["Authorization"] for _, h, _ in http.calls} == {"Bearer tok"}
    assert len(http.calls) == 4 and desk.state["files"] == []  # the test file is the test's own
    gaps = [b[2] - a[2] for a, b in zip(http.calls, http.calls[1:], strict=False)]
    assert min(gaps) >= 1.0


def test_the_test_asks_for_a_whole_calendar_month_as_the_job_will(tmp_path):
    _, http, _, _, _ = tested(tmp_path)
    assert http.urls("/historical-candle/")[0].endswith("/1minute/2026-07-31/2026-07-01")


def test_an_older_phone_reports_where_it_kept_the_file_and_the_screen_shows_that(tmp_path):
    older = "Android/data/com.obscan.app/files/Download/upstox_expired/NIFTY_2026-08-25_test.zip"

    def saver(path, name):
        return json.dumps({"ok": True, "uri": "content://com.obscan.app.exports/downloads/" + name, "where": older})

    desk, _, _, _, _ = tested(tmp_path, saver=saver)
    assert desk.state["test"]["file"]["where"] == older


def test_the_job_needs_a_passed_test_and_a_fresh_login(tmp_path):
    desk, _, clock, store, _ = make_desk(tmp_path)

    async def body():
        with pytest.raises(ValueError, match="Test"):
            desk.start(["A"])
        clock.t = ist(2026, 12, 29, 3, 31)  # the 03:30 reset ended the login
        with pytest.raises(ValueError, match="log in to Upstox"):
            desk.start_test()
    run(body())


def test_set_a_runs_end_to_end_and_saves_one_zip_per_expiry_in_order(tmp_path):
    saved = []

    def saver(path, name):
        saved.append(name)
        return json.dumps({"ok": True, "uri": f"content://media/external/downloads/{len(saved)}"})

    desk, http, clock, _, _ = tested(tmp_path, saver=saver)
    run(finish(desk, lambda: desk.start(["A"])))
    assert desk.state["status"] == "done"
    assert saved == ["NIFTY_2026-08-25_test.zip", "NIFTY_2026-07-07_p01.zip", "NIFTY_2026-07-14_p01.zip",
                     "BANKNIFTY_2026-07-28_p01.zip", "NIFTY_2026-08-25_p01.zip"]
    files = desk.state["files"]
    assert files[0]["where"] == "Download/upstox_expired/NIFTY_2026-07-07_p01.zip"
    assert all(f["uri"].startswith("content://") for f in files)
    assert desk.state["test"]["file"]["where"] == "Download/upstox_expired/NIFTY_2026-08-25_test.zip"
    assert not list((tmp_path / "expired" / "out").glob("*.zip"))  # saved to Download, not kept twice
    assert not any((tmp_path / "expired" / "work").iterdir())
    assert len(http.urls("/option/contract")) == 4  # the test's list of 25 Aug is used again
    assert len(http.urls("/expiries")) == 2
    assert len(http.urls("/historical-candle/")) == 2 + 6 + 2 + 2 + 12
    view = desk.view()
    assert view["line"] == "All 4 expiries done; 4 files saved." and view["requests_left"] == 0
    assert view["folder"] == "Download/upstox_expired" and view["files_total"] == 4


def test_rows_of_a_saved_expiry_cover_every_contract(tmp_path):
    desk, _, _, _, _ = tested(tmp_path)
    run(finish(desk, lambda: desk.start(["A"])))
    text = _zip_csv(tmp_path / "expired" / "out" / "NIFTY_2026-07-07_p01.zip")
    rows = [line.split(",") for line in text.splitlines()[1:]]
    assert len(rows) == 6 * 3
    assert {(r[4], r[5]) for r in rows} == {(k, t) for k in ("24400", "24500", "24600") for t in ("CE", "PE")}
    assert {r[13] for r in rows} == {"65"} and all(r[1].endswith("+05:30") for r in rows)
    bank = _zip_csv(tmp_path / "expired" / "out" / "BANKNIFTY_2026-07-28_p01.zip").splitlines()
    assert bank[1].split(",")[2:6] == ["BANKNIFTY", "2026-07-28", "52000", "CE"]
    august = _zip_csv(tmp_path / "expired" / "out" / "NIFTY_2026-08-25_p01.zip").splitlines()[1:]
    assert len(august) == 6 * 2 * 3 and august[0].startswith("2026-07-01,") and august[-1].startswith("2026-08-01,")


def test_stop_keeps_the_place_and_resume_after_a_restart_fetches_nothing_twice(tmp_path):
    desk, http, clock, store, _ = tested(tmp_path)
    http.on_call = lambda h, url: desk.stop() if len(h.urls("/historical-candle/")) == 4 else None
    run(finish(desk, lambda: desk.start(["A"])))
    assert desk.state["status"] == "stopped" and "Resume" in desk.state["reason"]
    first = list(http.urls("/historical-candle/"))
    again = ExpiredDesk(tmp_path / "expired", store, http=http, clock=clock, sleep=desk._sleep)
    assert again.state["status"] == "stopped" and again.state["test"]["status"] == "passed"
    assert len(again.pacer.sent) == len(http.calls)  # the pace carries over the restart
    http.on_call = None
    run(finish(again, lambda: again.start(["A"])))
    assert again.state["status"] == "done"
    candle_urls = http.urls("/historical-candle/")
    assert len(candle_urls) == 24 and len(set(candle_urls[2:])) == 22  # after the test's two, each once
    assert first == candle_urls[:len(first)]


def test_a_crash_mid_run_reads_back_as_stopped(tmp_path):
    root = tmp_path / "expired"
    root.mkdir()
    (root / "state.json").write_text(json.dumps({"status": "running", "test": {"status": "running"}}))
    desk = ExpiredDesk(root, None)
    assert desk.state["status"] == "stopped" and desk.state["test"]["status"] == "failed"
    (root / "state.json").write_text("{not json")
    assert ExpiredDesk(root, None).state["status"] == "idle"


def test_inside_market_hours_it_waits_until_1531(tmp_path):
    desk, http, clock, _, _ = make_desk(tmp_path, t=ist(2026, 12, 29, 10, 0), token_at=ist(2026, 12, 29, 8, 40))

    async def body():
        desk.start_test()
        await asyncio.sleep(0)
        assert desk.view()["status"] == "waiting" and "09:00-15:31" in desk.view()["reason"]
        await desk._task
    run(body())
    assert desk.state["test"]["status"] == "passed"
    assert min(t for _, _, t in http.calls) >= ist(2026, 12, 29, 15, 31)


def test_stop_wakes_a_real_wait_at_once(tmp_path):
    desk, http, _, _, _ = make_desk(tmp_path, t=ist(2026, 12, 29, 10, 0), token_at=ist(2026, 12, 29, 8, 40),
                                    real_sleep=True)

    async def body():
        desk.start_test()
        await asyncio.sleep(0.05)
        assert desk.running and desk.view()["running"] is True
        desk.stop()
        await asyncio.wait_for(desk._task, 2)
    run(body())
    assert desk.state["test"]["status"] == "failed" and "Stopped" in desk.state["test"]["detail"]
    assert http.calls == []



def test_a_429_or_5xx_backs_off_and_carries_on(tmp_path):
    desk, http, clock, _, naps = tested(tmp_path, fail={"historical-candle": [429, 503]})
    assert BACKOFF_SEC[0] in naps and BACKOFF_SEC[1] in naps
    retried = http.urls("/historical-candle/")
    assert len(retried) == 4 and len(set(retried)) == 2


def test_endless_failures_pause_the_job_with_the_reason(tmp_path):
    desk, _, _, _, _ = make_desk(tmp_path, fail={"/expiries": [503] * 20})
    run(finish(desk, desk.start_test))
    assert desk.state["test"]["status"] == "failed" and "kept failing" in desk.state["test"]["detail"]


def test_a_login_without_upstox_plus_stops_with_that_reason(tmp_path):
    desk, _, _, _, _ = make_desk(tmp_path, fail={"/expiries": [403]})
    run(finish(desk, desk.start_test))
    assert desk.state["test"]["status"] == "failed" and "Plus" in desk.state["test"]["detail"]


def test_a_401_waits_for_the_next_login_and_carries_on_with_it(tmp_path):
    desk, http, clock, store, naps = make_desk(tmp_path, fail={"historical-candle": [401]})

    def login_later(http_, url):
        if len(http_.calls) == 3:  # the refused call; the user logs in again a little later
            store.save(store.load().with_auth("upstox", access_token="tok2", token_time=int(clock.t) + 30))
    http.on_call = login_later
    run(finish(desk, desk.start_test))
    assert desk.state["test"]["status"] == "passed"
    assert http.calls[-1][1]["Authorization"] == "Bearer tok2"
    assert expireddesk.LOGIN_POLL_SEC in naps


def test_a_refused_month_is_noted_and_the_job_goes_on(tmp_path):
    desk, http, clock, _, _ = tested(tmp_path)
    http.fail = {"NIFTY24400CE": [400]}
    run(finish(desk, lambda: desk.start(["A"])))
    assert desk.state["status"] == "done" and desk.state["skipped"] == 1
    assert "NIFTY 24400 CE" in desk.state["errors"][0]["what"]
    rows = _zip_csv(tmp_path / "expired" / "out" / "NIFTY_2026-07-07_p01.zip").splitlines()[1:]
    assert len(rows) == 5 * 3


def test_many_refusals_in_a_row_pause_the_job(tmp_path, monkeypatch):
    monkeypatch.setattr(expireddesk, "MAX_REFUSED_IN_ROW", 5)
    desk, http, _, _, _ = tested(tmp_path)
    http.fail = {"historical-candle": [400] * 50}
    run(finish(desk, lambda: desk.start(["A"])))
    assert desk.state["status"] == "paused" and "refused 5 requests in a row" in desk.state["reason"]
    assert len(http.urls("/historical-candle/")) == 2 + 5


def test_an_answer_that_is_not_json_is_skipped(tmp_path):
    desk, http, _, _, _ = tested(tmp_path)
    http.raw = {"NIFTY24400PE": b"<html>busy</html>"}
    run(finish(desk, lambda: desk.start(["A"])))
    assert desk.state["status"] == "done" and "not JSON" in desk.state["errors"][0]["detail"]


def test_a_failed_save_pauses_and_resume_saves_it(tmp_path):
    state = {"ok": False}

    def saver(path, name):
        return json.dumps({"ok": True, "uri": "content://media/1"} if state["ok"] or "test" in name
                          else {"ok": False, "error": "no space left"})

    desk, http, clock, store, _ = tested(tmp_path, saver=saver)
    run(finish(desk, lambda: desk.start(["A"])))
    assert desk.state["status"] == "paused" and "no space left" in desk.state["reason"]
    state["ok"] = True
    before = len(http.urls("/historical-candle/"))
    run(finish(desk, lambda: desk.start(["A"])))
    assert desk.state["status"] == "done" and len(desk.state["files"]) == 4
    assert len(http.urls("/historical-candle/")) == before + 2 + 2 + 12  # the saved rows were packed again


def test_a_saver_that_breaks_pauses_with_the_reason(tmp_path):
    def saver(path, name):
        raise RuntimeError("storage gone")

    desk, _, _, _, _ = make_desk(tmp_path, saver=saver)
    run(finish(desk, desk.start_test))
    assert desk.state["test"]["status"] == "failed" and "storage gone" in desk.state["test"]["detail"]


def test_the_test_says_when_upstox_lists_or_serves_nothing(tmp_path):
    cases = [({"nifty": ["2026-06-30"]}, "listed no NIFTY expiry"),
             ({"strikes": {}}, "listed no contract"),
             ({"candles": False}, "served no candle for 3 contracts")]
    for i, (fake, words) in enumerate(cases):
        desk, _, _, _, _ = make_desk(tmp_path / str(i), **fake)
        run(finish(desk, desk.start_test))
        assert desk.state["test"]["status"] == "failed" and words in desk.state["test"]["detail"]


def test_the_progress_line_and_estimate(tmp_path):
    desk, http, clock, _, _ = tested(tmp_path)
    http.on_call = lambda h, url: desk.stop() if len(h.urls("/historical-candle/")) == 4 else None
    run(finish(desk, lambda: desk.start(["A"])))
    view = desk.view()
    assert view["line"] == "Expiry 1 of 4: NIFTY options expiring 07 Jul 2026, contracts done 2 of 6"
    assert view["requests_left"] == 4 + 2 + 2 + 12 and view["unknown_expiries"] == 0
    assert view["minutes_left"] == round(20 * 1.2 / 60)
    assert view["choices"][0]["id"] == "A" and view["folder"].endswith("out")


def test_while_listing_the_line_says_so_and_unknown_expiries_are_counted(tmp_path):
    desk, http, clock, _, _ = tested(tmp_path)
    lines = []

    def on_call(h, url):
        if "/option/contract" in url:
            lines.append(desk.line())
            if len(h.urls("/option/contract")) == 3:
                desk.stop()
    http.on_call = on_call
    run(finish(desk, lambda: desk.start(["A"])))
    assert lines[0] == "Listing the contracts of each expiry: 1 of 4..."
    view = desk.view()
    assert view["unknown_expiries"] == 1 and view["listed"] is True


def test_empty_expiry_is_marked_and_skipped(tmp_path):
    desk, http, _, _, _ = tested(tmp_path, nifty=NIFTY_EXPIRIES + ["2026-08-04"])
    run(finish(desk, lambda: desk.start(["A"])))
    info = desk.state["targets"]["NIFTY_2026-08-04"]
    assert info["state"] == "empty" and info["contracts"] == 0 and desk.state["status"] == "done"


def test_clear_forgets_the_job_but_keeps_the_test_and_needs_a_stop(tmp_path):
    desk, _, _, _, _ = tested(tmp_path)

    async def body():
        desk.start(["A"])
        with pytest.raises(ValueError, match="Stop first"):
            desk.clear()
        with pytest.raises(ValueError, match="already running"):
            desk.start_test()
        desk.stop()
        await desk._task
    run(body())
    (tmp_path / "expired" / "out" / "NIFTY_2026-07-07_p01.zip.tmp").write_bytes(b"half")
    desk.clear()
    assert desk.state["test"]["status"] == "passed" and desk.state["plan"] == []
    assert not list((tmp_path / "expired" / "out").glob("*.tmp"))
    assert not (tmp_path / "expired" / "work").exists()


def test_without_the_apps_settings_nothing_runs(tmp_path):
    desk = ExpiredDesk(None, None)
    view = desk.view()
    assert view["status"] == "idle" and view["login"] is False and view["folder"] == "Download/upstox_expired"
    with pytest.raises(ValueError, match="settings"):
        run(desk.handle("POST", "/api/expired/test", {}))
    desk.stop()  # nothing to stop
    desk._save()  # nowhere to save: no error
    with pytest.raises(ValueError, match="settings"):
        desk._out()


def test_api_routes_through_the_controller(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    ctrl = Controller(store=store)

    async def body():
        view = await ctrl.dispatch("GET", "/api/expired")
        assert view["type"] == "expired" and view["status"] == "idle" and view["login"] is False
        with pytest.raises(ApiError) as err:
            await ctrl.dispatch("POST", "/api/expired/start", {"sets": ["A"]})
        assert err.value.status == 400
        with pytest.raises(ApiError):
            await ctrl.dispatch("POST", "/api/expired/nope", {})
        with pytest.raises(ApiError):
            await ctrl.dispatch("PUT", "/api/expired", {})
        assert (await ctrl.dispatch("POST", "/api/expired/stop", {}))["running"] is False
    run(body())
    assert mobile.busy() is False


def test_choices_must_be_known_sets(tmp_path):
    desk, _, _, _, _ = tested(tmp_path)

    async def body():
        with pytest.raises(ValueError, match="choose"):
            desk.start(["nope"])
        desk.start(["futures", "A"])
        assert desk.state["sets"] == ["A", "futures"]
        desk.stop()
        await desk._task
    run(body())


def test_the_pacer_carries_its_count_across_a_restart():
    p = Pacer(gap=1.0, cap=3, span=1800.0)
    for t in (60.0, 61.0, 125.0):
        p.note(t)
    counts = p.recent(130.0)
    assert counts == {"1": 2, "2": 1}
    q = Pacer(gap=1.0, cap=3, span=1800.0)
    q.restore(counts)
    assert sorted(q.sent) == [120.0, 120.0, 180.0]  # never earlier than they were sent
    assert q.wait(200.0) == pytest.approx(120.0 + 1800.0 - 200.0)
    assert p.recent(60.0 + 1800.0 + 70.0) == {}


def test_the_bytes_received_are_counted(tmp_path):
    desk, http, _, _, _ = tested(tmp_path)
    assert desk.state["requests"] == 4 and desk.state["bytes"] > 0


def test_only_the_expired_instruments_api_can_be_called(tmp_path):
    desk, http, _, _, _ = make_desk(tmp_path)
    for url in ("https://api.upstox.com/v2/order/place", "https://api.upstox.com/v2/portfolio/long-term-holdings",
                "https://api.upstox.com/v2/user/get-funds-and-margin", "https://example.com/v2/expired-instruments/x"):
        with pytest.raises(ValueError, match="only Upstox's expired-instruments API"):
            run(desk._get(url))
    assert http.calls == []


def test_a_refusal_during_the_test_says_which_contract_and_month(tmp_path):
    desk, _, _, _, _ = make_desk(tmp_path, fail={"historical-candle": [400]})
    run(finish(desk, desk.start_test))
    detail = desk.state["test"]["detail"]
    assert desk.state["test"]["status"] == "failed" and "Upstox refused NIFTY 24500 CE for 01 Jul-31 Jul 2026" in detail


def test_an_app_stop_mid_job_is_saved_as_stopped(tmp_path):
    desk, http, clock, store, _ = tested(tmp_path)

    async def body():
        desk.start(["A"])
        await asyncio.sleep(0)
        desk._task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await desk._task
    run(body())
    assert desk.state["status"] == "stopped" and "The app stopped" in desk.state["reason"]
    saved = json.loads((tmp_path / "expired" / "state.json").read_text())
    assert saved["status"] == "stopped"


def test_an_unexpected_error_pauses_without_taking_the_engine_down(tmp_path):
    desk, http, _, _, _ = tested(tmp_path)

    def broken(url, headers=None):
        raise RuntimeError("socket wrapper broke")
    http.get = broken
    run(finish(desk, lambda: desk.start(["A"])))
    assert desk.state["status"] == "paused" and "RuntimeError: socket wrapper broke" in desk.state["reason"]
