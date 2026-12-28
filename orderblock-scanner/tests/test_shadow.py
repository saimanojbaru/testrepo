"""The shadow bucket: NIFTY's expiry calendar, each experiment's window, the two experiments' rules from entry to exit
on made-up quotes, and a record kept apart from the registered forward test."""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from obscan import options, shadow
from obscan.calendar import nifty_expiry, session_before
from obscan.controller import Controller
from obscan.costs import RATES, RATES_FROM_APR_2026, charges
from obscan.drivers import PriceBook
from obscan.feeds.base import Tick
from obscan.options import Contract, OptionDesk, Quote, trade_time
from obscan.shadow import (
    EXPERIMENTS,
    LOG_FILE,
    OPEN_FILE,
    SHADOW_FILE,
    Job,
    ShadowBook,
    ShadowRun,
    got_from,
    hour_of,
    legs,
    next_window,
    read_shadow,
    result,
    strike_of,
)
from obscan.strategydesk import TRADES_FILE, Context, StrategyDesk, sample_message, shadow_tally_text, strategies_text
from obscan.timeutil import day_start_utc


def fetch(desk: OptionDesk, job: Job, watched: set[str], clock: Callable[[], float]) -> shadow.Got:
    """A job's quotes asked of the broker on their own, as the app's option snapshot asks for them (with the recorder's
    contracts besides): the legs, one live request, the quotes taken out."""
    expiry, contracts = legs(desk, job, watched, clock)
    quotes = desk.quotes(contracts, job.spot, live=True) if contracts else {}
    return got_from(int(clock()), expiry, contracts, quotes)


def day_of(y: int, m: int, d: int) -> int:
    return (date(y, m, d) - date(1970, 1, 1)).days


def at(hh: int, mm: int, day: int, ss: int = 0) -> int:
    return day_start_utc(day) + hh * 3600 + mm * 60 + ss


MON, TUE = day_of(2026, 12, 28), day_of(2026, 12, 29)
EVE, EXP = day_of(2027, 1, 4), day_of(2027, 1, 5)  # a Monday eve and its Tuesday expiry


class Desk:
    """Made-up NIFTY contracts for the given expiries, and quotes from ``book``: (kind, strike) -> (last, bid, ask),
    each last traded ``age`` seconds before the request unless ``ltt`` says when."""

    def __init__(self, *expiry_days: int) -> None:
        self.expiries = list(expiry_days)
        self.book: dict[tuple[str, float], tuple[float, float | None, float | None]] = {}
        self.ltt: dict[tuple[str, float], int] = {}
        self.age = 10
        self.now = 0
        self.fail = False
        self.asked: list[list[str]] = []

    def contracts(self, underlying: str, spot: float, watched: set[str]) -> list[Contract]:
        return [Contract(f"NSE_FO|{day}{kind}{strike}", underlying, kind, float(strike),
                         day_start_utc(day) + (15 * 60 + 30) * 60, 65, f"NIFTY {strike} {kind}")
                for day in self.expiries for kind in ("CE", "PE") for strike in range(24_000, 28_001, 50)]

    def quotes(self, contracts: list[Contract], spot: float, live: bool = False) -> dict[str, Quote]:
        assert live  # a fill is always the quote at that moment, never a cached one
        if self.fail:
            raise OSError("broker down")
        self.asked.append([c.label for c in contracts])
        out = {}
        for c in contracts:
            row = self.book.get((c.kind, c.strike))
            if row is not None:
                out[c.key] = Quote(row[0], row[1], row[2], ltt=self.ltt.get((c.kind, c.strike), self.now - self.age))
        return out


def drive(run: ShadowRun, desk: Desk, start: int, end: int, nifty, step: int = 5) -> None:
    """The app's shadow loop from ``start`` to ``end``: every ``step`` seconds, each job due is asked and handed in."""
    t = start
    while t <= end:
        desk.now = t
        for _ in range(10):
            job = run.due(t, nifty)
            if job is None:
                break
            try:
                got = fetch(desk, job, {"NIFTY"}, lambda: t)  # type: ignore[arg-type]  # noqa: B023
            except Exception as exc:
                got = exc
            run.done(job, got, t)
            if isinstance(got, BaseException):
                break
        t += step


def closes(default: float | None, **at_minute: float | None):
    """NIFTY's 1-minute closes: ``default`` unless a minute (epoch // 60, as "m<minute>") is given."""
    table = {int(k[1:]): v for k, v in at_minute.items()}
    return lambda ts: table.get(ts // 60, default)


def condor_book(desk: Desk) -> None:
    desk.book = {("CE", 26000.0): (60.0, 59.5, 60.5), ("PE", 26000.0): (55.0, 54.5, 55.5),
                 ("CE", 26100.0): (25.0, 24.8, 25.2), ("PE", 25900.0): (22.0, 21.8, 22.2),
                 ("CE", 26500.0): (2.0, 1.95, 2.05), ("PE", 25500.0): (3.0, 2.95, 3.05)}


def wing_book(desk: Desk, pe: float, ce: float) -> None:
    desk.book.update({("PE", 25850.0): (pe, pe - 0.5, pe + 0.5), ("CE", 26250.0): (ce, ce - 0.5, ce + 0.5),
                      ("CE", 25950.0): (110.0, 109.5, 110.5), ("PE", 26150.0): (105.0, 104.5, 105.5)})


# ----- the calendar and the windows --------------------------------------------------------------------------------
def test_niftys_expiry_is_the_tuesday_or_the_session_before_a_tuesday_holiday() -> None:
    assert nifty_expiry(MON) == TUE and nifty_expiry(TUE) == TUE
    assert nifty_expiry(TUE + 1) == EXP
    # Republic Day 2027 falls on a Tuesday: that week's expiry is Monday 25 Jan
    assert nifty_expiry(day_of(2027, 1, 20)) == day_of(2027, 1, 25)
    assert nifty_expiry(day_of(2027, 1, 26)) == day_of(2027, 2, 2)  # the holiday itself: the next week's
    assert session_before(TUE) == MON and session_before(MON) == day_of(2026, 12, 24)  # over Christmas


def test_each_experiment_has_its_next_window_and_the_condor_sits_out_a_monday_expiry() -> None:
    condor, wing = EXPERIMENTS["eve_condor"], EXPERIMENTS["wing_ratio"]
    assert next_window(condor, at(13, 30, MON)) == (at(15, 20, MON), at(15, 21, MON), TUE)  # today: the expiry's eve
    assert next_window(condor, at(15, 20, MON, 30))[0] == at(15, 20, MON)  # still open through 15:20
    assert next_window(condor, at(15, 21, MON))[:2] == (at(15, 20, EVE), at(15, 21, EVE))
    assert next_window(wing, at(13, 30, MON)) == (at(12, 1, TUE), at(14, 52, TUE), TUE)  # 12:01:00 to 14:51:00
    assert next_window(wing, at(14, 51, TUE))[2] == TUE and next_window(wing, at(14, 52, TUE))[2] == EXP
    # Monday 25 Jan 2027's expiry: its eve is Friday 22 Jan, not the calendar day before, so the next is 1 Feb's
    assert next_window(condor, at(10, 0, day_of(2027, 1, 20)))[0] == at(15, 20, day_of(2027, 2, 1))
    assert next_window(wing, at(10, 0, day_of(2027, 1, 20)))[0] == at(12, 1, day_of(2027, 1, 25))


def test_both_experiments_carry_the_research_rules_and_a_print_that_moves_with_any_number() -> None:
    condor, wing = EXPERIMENTS["eve_condor"], EXPERIMENTS["wing_ratio"]
    assert not condor.pending and not wing.pending
    assert (condor.code, wing.code) == ("SHADOW_EVE_CONDOR", "SHADOW_WING_RATIO")
    assert "K+100" in condor.rules and "K-500" in condor.rules and "10% of capital" in condor.rules
    for text in ("1.576", "-1.703", "-0.0089/0.5446", "+0.0194/0.5578", "Rs 25,000", "15:14"):
        assert text in wing.rules, text
    assert "0.5% of the premium" in condor.rules and "0.5% of the premium" in wing.rules
    assert "12:01:00, 12:06:00 ... 14:51:00" in wing.rules and "the hour the bar starts in" in wing.rules
    assert "a deliberate change, as the backtest capped at 15:20" in wing.rules
    assert "t+60s is its exit, and t+0 (15:20:00 for the close) a minute early" in condor.rules
    for exp in (condor, wing):
        assert "0.15% of the sell premium (from 1 Apr 2026)" in exp.rules
        assert "t+60s is the backtest-equivalent fill" in exp.rules and "a faster fill" in exp.rules
        assert dict(exp.params)["option_charges"][0] == 0.0015  # the STT is in the print
    assert condor.fingerprint() != wing.fingerprint()
    nudged = replace(wing, params=tuple((k, (1.6, -1.703) if k == "z" else v) for k, v in wing.params))
    assert nudged.fingerprint() != wing.fingerprint()  # a threshold alone changes the print
    assert hash(condor) and hash(wing)  # frozen with hashable numbers
    assert strike_of(26012.4) == 26000.0 and strike_of(26037.6) == 26050.0
    assert hour_of(12 * 60) == (-0.0089, 0.5446) and hour_of(12 * 60 + 15) == (0.0098, 0.5687)
    assert hour_of(14 * 60 + 50) == (-0.0056, 0.4913)
    with pytest.raises(ValueError):
        hour_of(11 * 60)


# ----- the quotes --------------------------------------------------------------------------------------------------
def test_the_shadow_fingerprints_are_pinned_and_the_plain_names_are_not_in_them() -> None:
    """0.23.0 renamed both experiments for the Trading ideas tab. A name, a code and the plain words are display
    only: the fingerprint covers the rules, the numbers and the window, so the paper record carries on unchanged."""
    assert {k: e.fingerprint() for k, e in EXPERIMENTS.items()} == {"wing_ratio": "1aab2422a3c2",
                                                                    "eve_condor": "505fdd780f03"}
    assert EXPERIMENTS["wing_ratio"].name == "Expiry-day option skew buy"
    assert EXPERIMENTS["eve_condor"].name == "Expiry-eve range trade (condor)"
    for e in EXPERIMENTS.values():
        assert replace(e, name="x", code="y", plain="z").fingerprint() == e.fingerprint()


def test_a_quote_carries_its_last_trade_time_from_either_broker(monkeypatch) -> None:
    kite = int(datetime(2021, 6, 8, 10, 15, 52, tzinfo=UTC).timestamp())  # 15:45:52 in India
    assert trade_time("1757000551130") == 1757000551  # Upstox: epoch milliseconds
    assert trade_time("2021-06-08 15:45:52") == kite  # Kite: the Indian time
    assert trade_time(None) is None and trade_time("") is None and trade_time("soon") is None
    assert trade_time(1757000551) == 1757000551
    row = {"last_price": 101.5, "last_trade_time": "2021-06-08 15:45:52",
           "depth": {"buy": [{"price": 101.0}], "sell": [{"price": 102.0}]}}
    assert options._depth_quote(row) == Quote(101.5, 101.0, 102.0, 0.0, 0.0, kite)
    calls: list[list[str]] = []

    def asked(http, token, keys):  # noqa: ANN001, ANN202
        calls.append(keys)
        return {k: Quote(10.0, 9.9, 10.1, ltt=99) for k in keys}

    monkeypatch.setattr(options, "upstox_quotes", asked)
    desk = OptionDesk("upstox", http=object(), token="t", clock=lambda: 100.0)  # type: ignore[arg-type]
    c = Contract("NSE_FO|1", "NIFTY", "CE", 26000.0, 200, 65, "NIFTY 26000 CE")
    desk.quotes([c], 26000.0)
    desk.quotes([c], 26000.0)
    assert len(calls) == 1  # the overlay's 5-second cache
    assert desk.quotes([c], 26000.0, live=True)[c.key].ltt == 99
    assert len(calls) == 2  # a shadow fill is always asked of the broker
    practice = Contract("SIM|1", "NIFTY", "CE", 26000.0, 1_000 + 86_400, 65, "NIFTY 26000 CE")
    assert OptionDesk("sim", clock=lambda: 1_000.0).quotes([practice], 26000.0)[practice.key].ltt == 1000


def test_the_result_is_at_last_prices_less_costs_and_slippage_and_at_the_bid_and_ask_less_costs() -> None:
    long_leg = {"side": 1, "in": {"t0": {"last": 110.0, "bid": 109.5, "ask": 110.5}},
                "out": {"t0": {"last": 130.0, "bid": 129.5, "ask": 130.5}}}
    r = result([long_leg], 195, "t0")
    assert r["gross_last"] == 3900.0 and r["slippage"] == pytest.approx(0.005 * 240 * 195)
    assert r["charges_last"] == pytest.approx(round(fees(110 * 195, 130 * 195), 2))
    assert r["net_last"] == pytest.approx(3900 - fees(110 * 195, 130 * 195) - 234, abs=0.01)
    assert r["gross_quotes"] == pytest.approx((129.5 - 110.5) * 195)  # bought at the ask, sold at the bid
    assert r["net_quotes"] == pytest.approx((129.5 - 110.5) * 195 - fees(110.5 * 195, 129.5 * 195), abs=0.01)
    short_leg = {"side": -1, "in": {"t0": {"last": 25.0, "bid": 24.8, "ask": 25.2}},
                 "out": {"t0": {"last": 40.0, "bid": 39.8, "ask": 40.2}}}
    s = result([short_leg], 260, "t0")
    assert s["gross_last"] == -3900.0 and s["gross_quotes"] == pytest.approx(-(40.2 - 24.8) * 260)
    assert s["charges_last"] == pytest.approx(round(fees(40 * 260, 25 * 260), 2))  # bought back at 40
    missing = result([{**long_leg, "out": {}}], 195, "t0")
    assert missing["net_last"] is None and missing["net_quotes"] is None and missing["slippage"] is None
    assert result([], 65, "t0")["net_last"] is None


def fees(buy: float, sell: float) -> float:
    """The shadow bucket's charges for one buy and one sell of option premium: STT at 0.15% of the sell premium."""
    return charges("options", buy, sell, RATES_FROM_APR_2026)


def test_the_shadow_pays_the_option_stt_in_force_since_april_2026_and_the_zone_side_keeps_its_rates() -> None:
    """The research's check: 0.15% of the sell premium from 1 Apr 2026 (it was 0.1%). Only the shadow bucket moves:
    the zone alerts' option overlay, the journal and the registered tests keep their rates until the owner decides."""
    buy, sell = 110 * 195, 130 * 195
    assert fees(buy, sell) - charges("options", buy, sell) == pytest.approx(0.0005 * sell)
    assert result([{"side": 1, "in": {"t0": {"last": 110.0}}, "out": {"t0": {"last": 130.0}}}], 195,
                  "t0")["charges_last"] == pytest.approx(round(fees(buy, sell), 2))
    assert RATES["options"].stt_sell == 0.001 and RATES["futures"].stt_sell == 0.0002  # the zone side, unchanged
    assert options.charges(110.0, 130.0, 3, 65) == pytest.approx(charges("options", buy, sell))  # the overlay too
    assert RATES_FROM_APR_2026["options"].stt_sell == 0.0015 and RATES_FROM_APR_2026["futures"].stt_sell == 0.0005
    assert RATES_FROM_APR_2026["cash"] == RATES["cash"]


# ----- SHADOW_EVE_CONDOR ---------------------------------------------------------------------------------------------
def test_the_condor_enters_at_1520_and_closes_the_minute_after_nifty_leaves_the_straddle(tmp_path) -> None:
    run, desk = ShadowRun(ShadowBook(tmp_path), tmp_path), Desk(EXP, day_of(2027, 1, 12))
    condor_book(desk)
    drive(run, desk, at(15, 0, EVE), at(15, 22, EVE), closes(26012.4))
    (pos,) = run.positions
    d = pos["decision"]
    assert (d["k"], d["p"], d["credit"], d["nifty"]) == (26000.0, 115.0, 42.0, 26012.4)
    assert pos["lots"] == math.floor(0.10 * 1_000_000 / ((400 - 42) * 65)) == 4 and pos["qty"] == 260
    assert pos["state"] == "open" and pos["in_at"] == at(15, 20, EVE) and pos["expiry"] == EXP
    assert [(leg["kind"], leg["strike"], leg["side"]) for leg in pos["legs"]] == [
        ("CE", 26100.0, -1), ("PE", 25900.0, -1), ("CE", 26500.0, 1), ("PE", 25500.0, 1)]
    leg = pos["legs"][0]
    assert leg["in"]["t0"] == {"ts": at(15, 20, EVE), "last": 25.0, "bid": 24.8, "ask": 25.2,
                               "ltt": at(15, 20, EVE) - 10, "src": "request"}  # 15:20: after the stream's 15:10
    assert leg["in"]["t60"]["ts"] == at(15, 21, EVE) and leg["expiry"] == day_start_utc(EXP) + 930 * 60
    assert desk.asked[0][:2] == ["NIFTY 26000 CE", "NIFTY 26000 PE"] and len(desk.asked) == 2  # entry, t+60
    view = run.view(at(15, 25, EVE))["experiments"][1]
    assert view["key"] == "eve_condor" and "outside 25,885.00 to 26,115.00" in view["open"][0]["text"]
    # the expiry day: NIFTY closes 26,120 at the 10:30 bar, 120 from K and more than P (115)
    desk.book.update({("CE", 26100.0): (40.0, 39.8, 40.2), ("PE", 25900.0): (1.0, 0.95, 1.05),
                      ("CE", 26500.0): (0.5, 0.45, 0.55), ("PE", 25500.0): (0.1, 0.05, 0.15)})
    drive(run, desk, at(9, 0, EXP), at(10, 40, EXP), closes(26010.0, **{f"m{at(10, 30, EXP) // 60}": 26120.0}))
    assert run.positions == []
    (row,) = [r for r in run.book.records if r["status"] == "closed"]
    assert row["out_at"] == at(10, 31, EXP) and row["trigger"] == {"bar": "10:30", "nifty": 26120.0}
    assert "more than P (115.00)" in row["exit_reason"] and row["gaps"] == []
    pnl = row["pnl"]["t0"]
    assert pnl["gross_last"] == pytest.approx(-3900 + 5460 - 390 - 754)
    assert pnl["slippage"] == pytest.approx(0.005 * (65 + 23 + 2.5 + 3.1) * 260)
    legs = [(25.0, 40.0, -1), (22.0, 1.0, -1), (2.0, 0.5, 1), (3.0, 0.1, 1)]
    cost = sum(fees((b if s < 0 else a) * 260, (a if s < 0 else b) * 260) for a, b, s in legs)
    assert pnl["net_last"] == pytest.approx(416 - cost - pnl["slippage"], abs=0.05)
    assert pnl["net_quotes"] is not None and pnl["net_quotes"] < pnl["gross_last"]
    assert row["pnl"]["t60"]["gross_last"] == pnl["gross_last"]  # the same made-up quotes a minute later
    assert row["bucket"] == "shadow" and row["rules_fingerprint"] == EXPERIMENTS["eve_condor"].fingerprint()
    assert not (tmp_path / TRADES_FILE).exists()  # never the registered record
    assert [r["status"] for r in read_shadow(tmp_path / SHADOW_FILE)] == ["closed"]
    tally = run.view(at(11, 0, EXP))["experiments"][1]
    assert (tally["n"], tally["wins"], tally["mean_net"]) == (1, int(pnl["net_last"] > 0), pnl["net_last"])
    assert tally["recent"][0]["net_last"] == pnl["net_last"] and tally["open"] == []
    later = row["pnl"]["t60"]["net_last"]  # the backtest-equivalent fill: a minute after each moment
    assert (tally["t60"]["n"], tally["t60"]["mean_net"], tally["recent"][0]["net_last_t60"]) == (1, later, later)
    assert tally["t60"]["label"] == "the backtest-equivalent fill (t+60s)" and tally["label"] == "the faster fill (t+0)"
    text = shadow_tally_text(tally)
    assert text.startswith("At the backtest-equivalent fill (t+60s): 1 paper trade, ") and "At the faster fill" in text


def test_the_condor_closes_at_1520_when_nifty_stays_inside_and_notes_the_minutes_it_did_not_see() -> None:
    run, desk = ShadowRun(ShadowBook(None), None), Desk(EXP)
    condor_book(desk)
    drive(run, desk, at(15, 19, EVE), at(15, 22, EVE), closes(26012.4))
    seen = closes(26050.0, **{f"m{m}": None for m in range(at(9, 15, EXP) // 60, at(9, 30, EXP) // 60)})
    drive(run, desk, at(9, 14, EXP), at(15, 22, EXP), seen, step=10)
    (row,) = run.book.records
    assert row["status"] == "closed" and row["out_at"] == at(15, 20, EXP)
    assert row["exit_reason"] == ("NIFTY stayed within P of K in every minute the feed priced (15 it did not): "
                                  "closed at 15:20 on the expiry day")
    assert row["gaps"] == [["09:15", "09:29"]]  # the feed sent no price in those minutes


def test_the_condor_sits_out_stale_straddles_wrong_expiries_and_late_starts() -> None:
    stale = Desk(EXP)
    condor_book(stale)
    stale.ltt[("PE", 26000.0)] = at(15, 16, EVE)  # four minutes before 15:20
    run = ShadowRun(ShadowBook(None), None)
    drive(run, stale, at(15, 19, EVE), at(15, 22, EVE), closes(26012.4))
    (row,) = run.book.records
    assert row["status"] == "skipped" and "more than 3 minutes old" in row["note"] and run.positions == []
    wrong = Desk(EXP + 1)  # the listed weekly expires on Wednesday: not the next calendar day
    condor_book(wrong)
    run = ShadowRun(ShadowBook(None), None)
    drive(run, wrong, at(15, 19, EVE), at(15, 22, EVE), closes(26012.4))
    assert "not the next calendar day" in run.book.records[0]["note"]
    run = ShadowRun(ShadowBook(None), None)
    drive(run, Desk(EXP), at(15, 25, EVE), at(15, 26, EVE), closes(26012.4))
    (late,) = run.book.records
    assert late["status"] == "missed" and "the app was not running at 15:20" in late["note"]
    run = ShadowRun(ShadowBook(None), None)
    drive(run, Desk(EXP), at(15, 19, EVE), at(15, 21, EVE), closes(None))
    assert "no NIFTY price" in run.book.records[0]["note"]
    quiet = ShadowRun(ShadowBook(None), None)
    drive(quiet, Desk(EXP), at(15, 0, MON + 2), at(15, 30, MON + 2), closes(26012.4))  # a Wednesday: no eve
    assert quiet.book.records == [] and quiet.positions == []
    drive(quiet, Desk(TUE), at(15, 25, MON), at(15, 40, MON), closes(26012.4))  # updated after 15:20 the day the
    assert quiet.book.records == [] and quiet.positions == [] and quiet.checks == []  # rules came: not "missed"
    drive(quiet, Desk(TUE), at(15, 0, MON - 4), at(15, 40, MON - 4), closes(26012.4))  # before them: nothing
    assert quiet.book.records == [] and quiet.checks == []
    today = Desk(TUE)
    condor_book(today)
    run = ShadowRun(ShadowBook(None), None)
    drive(run, today, at(15, 19, MON), at(15, 22, MON), closes(26012.4))  # running at 15:20 that day: it trades
    assert run.positions[0]["expiry"] == TUE and run.positions[0]["state"] == "open"


def test_a_failed_quote_is_asked_again_and_the_decision_is_missed_with_the_reason() -> None:
    desk = Desk(EXP)
    condor_book(desk)
    desk.fail = True
    run = ShadowRun(ShadowBook(None), None)
    drive(run, desk, at(15, 19, EVE), at(15, 20, EVE, 25), closes(26012.4), step=1)
    assert run.book.records == [] and "OSError: broker down" in run.failed[f"eve_condor:{EVE}"]
    drive(run, desk, at(15, 20, EVE, 30), at(15, 21, EVE), closes(26012.4), step=1)
    (row,) = run.book.records
    assert row["status"] == "missed" and "the quote request failed (OSError: broker down)" in row["note"]


def test_open_positions_and_decisions_outlive_a_restart(tmp_path) -> None:
    desk = Desk(EXP)
    condor_book(desk)
    first = ShadowRun(ShadowBook(tmp_path), tmp_path)
    drive(first, desk, at(15, 19, EVE), at(15, 20, EVE, 10), closes(26012.4))
    assert first.positions[0]["state"] == "entering"
    again = ShadowRun(ShadowBook(tmp_path), tmp_path)
    again.book.load()
    again.load()
    assert [p["id"] for p in again.positions] == [p["id"] for p in first.positions]
    drive(again, desk, at(15, 20, EVE, 15), at(15, 22, EVE), closes(26012.4))
    assert len(again.positions) == 1 and len(desk.asked) == 2  # no second entry; the t+60 look came
    assert again.positions[0]["state"] == "open" and again.checks[-1]["action"] == "entered"
    saved = json.loads((tmp_path / OPEN_FILE).read_text())
    assert saved["v"] == 1 and saved["positions"][0]["state"] == "open"
    (tmp_path / OPEN_FILE).write_text("not json")
    broken = ShadowRun(ShadowBook(tmp_path), tmp_path)
    broken.load()
    assert broken.positions == []


def test_a_condor_whose_expiry_day_passed_unseen_is_kept_as_missed() -> None:
    desk = Desk(EXP)
    condor_book(desk)
    run = ShadowRun(ShadowBook(None), None)
    drive(run, desk, at(15, 19, EVE), at(15, 22, EVE), closes(26012.4))
    drive(run, desk, at(9, 30, EXP + 1), at(9, 31, EXP + 1), closes(None))  # the app's next run: Wednesday
    (row,) = run.book.records
    assert row["status"] == "missed" and "pnl" not in row and row["gaps"] == [["09:15", "15:18"]]
    assert "no exit priced at 15:20" in row["notes"][-1]


# ----- SHADOW_WING_RATIO ---------------------------------------------------------------------------------------------
def test_the_wing_ratio_decides_at_each_5_minute_marks_1_minute_close_and_buys_the_call_on_a_dear_put(tmp_path) -> None:
    desk = Desk(EXP)
    run = ShadowRun(ShadowBook(tmp_path), tmp_path)
    wing_book(desk, 20.0, 20.0)
    nifty = closes(26030.0)
    drive(run, desk, at(11, 45, EXP), at(12, 2, EXP), nifty)
    assert desk.asked[0] == ["NIFTY 25850 PE", "NIFTY 26250 CE", "NIFTY 25950 CE", "NIFTY 26150 PE"]
    first = run.checks[-1]
    assert (first["bar"], first["k"], first["action"], first["ts"]) == ("12:00", 26050.0, "none", at(12, 1, EXP))
    assert first["z"] == pytest.approx((0.0 + 0.0089) / 0.5446, abs=1e-3)
    wing_book(desk, 30.0, 12.0)  # ln(2.5) = 0.916: z = 1.70 at the 12:05 bar, decided at 12:06:00
    drive(run, desk, at(12, 3, EXP), at(12, 8, EXP), nifty)
    (pos,) = run.positions
    assert pos["decision"]["signal"] == "CE" and pos["decision"]["z"] == pytest.approx(1.699, abs=1e-3)
    assert pos["decision"]["bar"] == "12:05" and pos["decided_at"] == pos["in_at"] == at(12, 6, EXP)
    assert pos["legs"][0]["label"] == "NIFTY 25950 CE" and pos["lots"] == 3 == math.floor(25_000 / (110 * 65))
    assert pos["legs"][0]["in"]["t60"]["ts"] == at(12, 7, EXP)  # the backtest's fill: the next minute's close
    assert pos["exit_at"] == at(12, 51, EXP) and pos["exit_reason"] == "45 minutes after the fill"
    drive(run, desk, at(12, 9, EXP), at(12, 12, EXP), nifty)
    assert run.checks[-1]["action"] == "held"  # one position at a time (the 12:10 bar, at 12:11:00)
    wing_book(desk, 20.0, 20.0)
    desk.book[("CE", 25950.0)] = (130.0, 129.5, 130.5)
    drive(run, desk, at(12, 13, EXP), at(12, 53, EXP), nifty)
    (row,) = run.book.records
    assert row["status"] == "closed" and row["out_at"] == at(12, 51, EXP) and run.positions == []
    assert row["legs"][0]["out"]["t60"]["ts"] == at(12, 52, EXP)  # the backtest's exit: 45 minutes after its fill
    assert row["pnl"]["t0"]["gross_last"] == pytest.approx(20 * 195)
    assert row["pnl"]["t0"]["gross_quotes"] == pytest.approx((129.5 - 110.5) * 195)
    view = run.view(at(13, 0, EXP))["experiments"][0]
    assert view["key"] == "wing_ratio" and view["n"] == 1 and view["wins"] == 1 and view["live"]
    assert view["t60"]["n"] == 1 and view["window"] == "05 Jan 12:01-14:51"
    assert view["last_check"]["action"] == "closed"
    logged = [json.loads(line) for line in (tmp_path / LOG_FILE).read_text().splitlines()]
    assert [(c["bar"], c["ts"]) for c in logged if c.get("bar")][:4] == [
        ("12:00", at(12, 1, EXP)), ("12:05", at(12, 6, EXP)), ("12:10", at(12, 11, EXP)), ("12:15", at(12, 16, EXP))]


def test_the_wing_reads_niftys_close_in_its_own_bar_and_takes_its_hour_from_the_bars_start() -> None:
    """The backtest decides on the close of the 1-minute candle starting on each 5-minute mark (12:01:00 for the 12:00
    bar), with the hour's mean and sd picked by that bar's start."""
    for hh, mm, hour in ((12, 10, (-0.0089, 0.5446)), (12, 15, (0.0098, 0.5687)), (14, 10, (0.0194, 0.5578))):
        desk = Desk(EXP)
        wing_book(desk, 20.0, 20.0)
        run = ShadowRun(ShadowBook(None), None)
        own = at(hh, mm, EXP) // 60  # NIFTY 26,030 (K 26,050, which is quoted) only in the bar's own minute
        drive(run, desk, at(hh, mm, EXP), at(hh, mm + 2, EXP), closes(26230.0, **{f"m{own}": 26030.0}))
        check = run.checks[-1]
        assert (check["bar"], check["ts"], check["k"]) == (f"{hh:02d}:{mm:02d}", at(hh, mm + 1, EXP), 26050.0)
        assert check["action"] == "none" and (check["mean"], check["sd"]) == hour


def test_the_wing_ratio_buys_the_put_on_a_cheap_put_and_exits_by_1514() -> None:
    desk = Desk(EXP)
    run = ShadowRun(ShadowBook(None), None)
    wing_book(desk, 10.0, 30.0)  # ln(1/3) = -1.10: z = -2.22 in the 14:15 hour
    drive(run, desk, at(14, 50, EXP), at(14, 52, EXP), closes(26030.0))
    (pos,) = run.positions
    assert pos["decision"]["bar"] == "14:50" and pos["decision"]["signal"] == "PE" and pos["in_at"] == at(14, 51, EXP)
    assert pos["legs"][0]["label"] == "NIFTY 26150 PE" and pos["exit_at"] == at(15, 14, EXP)
    assert pos["exit_reason"] == "15:14, the latest exit"
    assert len([c for c in run.checks if c["action"] == "missed"]) == 34  # the app started at 14:50
    stale = Desk(EXP)
    wing_book(stale, 30.0, 12.0)
    stale.age = 200
    quiet = ShadowRun(ShadowBook(None), None)
    drive(quiet, stale, at(12, 4, EXP), at(12, 6, EXP), closes(26030.0))
    assert quiet.checks[-1]["action"] == "skipped" and quiet.positions == []
    off = ShadowRun(ShadowBook(None), None)
    drive(off, Desk(EXP + 7), at(12, 4, EXP), at(12, 6, EXP), closes(26030.0))  # the weekly lists next week
    assert "the current weekly expires" in off.checks[-1]["note"]


# ----- the record and the tab ----------------------------------------------------------------------------------------
def test_a_pending_experiment_cannot_trade_and_one_with_rules_keeps_its_own_file(tmp_path, monkeypatch) -> None:
    book = ShadowBook(tmp_path)
    monkeypatch.setitem(shadow.EXPERIMENTS, "eve_condor", replace(EXPERIMENTS["eve_condor"], rules=""))
    with pytest.raises(ValueError, match="no rules yet"):
        book.add({"experiment": "eve_condor", "day": MON, "status": "skipped"})
    monkeypatch.undo()
    stored = book.add({"experiment": "eve_condor", "day": MON, "status": "skipped", "note": "test"})
    assert stored["bucket"] == "shadow" and stored["rules_fingerprint"] == EXPERIMENTS["eve_condor"].fingerprint()
    again = ShadowBook(tmp_path)
    again.load()
    assert again.records == [stored]
    (tmp_path / "blocked").write_text("a file, not a folder")
    blocked = ShadowBook(tmp_path / "blocked")
    assert blocked.add({"experiment": "eve_condor", "status": "skipped"})["bucket"] == "shadow"  # kept in memory
    view = ShadowRun(again, None).view(at(13, 30, MON))
    by = {e["key"]: e for e in view["experiments"]}
    assert by["eve_condor"]["skipped"] == 1 and by["eve_condor"]["n"] == 0 and by["eve_condor"]["recent"]
    assert by["wing_ratio"]["window"] == "29 Dec 12:01-14:51" and by["eve_condor"]["window"] == "28 Dec 15:20"
    assert all(not e["pending"] and e["rules"] and e["note"] == "" for e in by.values())
    assert "never counted" in view["note"] and "Rs 10 lakh" in view["note"]
    assert "backtest-equivalent fill (t+60s" in view["note"] and "faster fill (t+0" in view["note"]


def test_the_two_records_never_mix(tmp_path) -> None:
    registered_row = {"rule": "gap_fade", "symbol": "AAA", "day": TUE, "side": 1, "net_bps": 40.0, "checked": True}
    shadow_row = {"bucket": "shadow", "experiment": "eve_condor", "rule": "eve_condor", "day": TUE,
                  "status": "closed", "checked": True}
    both = json.dumps(registered_row) + "\n" + json.dumps(shadow_row) + "\nnot json\n"
    (tmp_path / TRADES_FILE).write_text(both)
    (tmp_path / SHADOW_FILE).write_text(both)
    d = StrategyDesk(tmp_path, lambda price: 17.0)
    d.load(at(9, 0, TUE))
    assert [r["rule"] for r in d.records] == ["gap_fade"]  # the registered tally never reads a shadow row
    assert [r["experiment"] for r in d.shadow.records] == ["eve_condor"]  # and the shadow bucket only its own
    assert list(read_shadow(tmp_path / "missing.jsonl")) == []


def test_telegram_shows_each_experiments_tally_and_open_position() -> None:
    desk = Desk(EXP)
    condor_book(desk)
    run = ShadowRun(ShadowBook(None), None)
    drive(run, desk, at(15, 19, EVE), at(15, 22, EVE), closes(26012.4))
    now = at(15, 25, EVE)
    ctx = Context(feed="sim", news="off", covered=None, trade_value=500_000.0, instrument="cash", universe=0,
                  alerts=False)
    text = strategies_text({**sample_message(now, ctx), "enabled": True, "shadow": run.view(now)})
    assert "Expiry-eve range trade (condor) (NIFTY options, the next day's expiry)" in text
    assert "No paper trades yet." in text
    assert "Open since 04 Jan 15:20: 4 lots: sell 26100 CE at 25.00" in text
    assert "Expiry-day option skew buy (NIFTY options, the expiring week): next 05 Jan 12:01-14:51" in text
    assert "buy 25500 PE at 3.00 (t+0). Credit 42.00" in text  # the fill prices are t+0's
    assert "Rules pending" not in text


def test_the_controller_runs_the_shadow_bucket_off_the_loop_and_never_in_practice() -> None:
    controller = Controller()
    assert asyncio.run(controller.option_step()) is False  # no runtime yet
    controller._strategy_prefs = replace(controller._strategy_prefs, enabled=True)
    controller.strategies.load(at(9, 0, EVE))  # as start() does when Signals is on
    desk = Desk(EXP)
    condor_book(desk)
    prices = PriceBook()
    prices.on_tick(Tick("NIFTY", at(15, 19, EVE, 30), 26012.4))
    now = [at(15, 20, EVE)]
    desk.now = now[0]
    rt = type("Rt", (), {"error": None, "practice": False, "options": desk, "prices": prices,
                         "scanner": type("S", (), {"symbols": ["NIFTY"]})(),
                         "exchange_now": staticmethod(lambda: now[0])})()
    controller.runtime = rt  # type: ignore[assignment]
    sent: list[dict] = []
    controller.hub.broadcast = sent.append  # type: ignore[method-assign]
    controller.strategies_message = lambda: {"type": "strategies"}  # type: ignore[method-assign]
    assert asyncio.run(controller.option_step()) is True
    assert controller.strategies.shadow_run.positions[0]["decision"]["k"] == 26000.0
    assert sent == [{"type": "strategies"}]
    assert asyncio.run(controller.option_step()) is False  # nothing more due until the t+60 look
    rt.practice = True  # type: ignore[attr-defined]
    now[0] += 60
    assert asyncio.run(controller.option_step()) is False  # practice prices are made up: never traded on


def test_a_job_for_known_legs_asks_for_exactly_them() -> None:
    desk = Desk(EXP)
    condor_book(desk)
    leg = {"kind": "CE", "strike": 26100.0, "key": f"NSE_FO|{EXP}CE26100", "expiry": 1, "lot": 65,
           "label": "NIFTY 26100 CE"}
    got = fetch(desk, Job("exit", "eve_condor", 5, 26000.0, held=(leg,)), set(), lambda: 7)  # type: ignore[arg-type]
    assert got.expiry is None and desk.asked == [["NIFTY 26100 CE"]] and got.legs[("CE", 26100.0)][1].ltp == 25.0
    with pytest.raises(LookupError):
        fetch(Desk(), Job("condor", "eve_condor", 5, 26000.0, wanted=(("CE", 26000.0),)),  # type: ignore[arg-type]
              set(), lambda: 7)


def test_late_looks_and_odd_quotes_are_noted_not_guessed() -> None:
    gap = Desk(EXP)
    condor_book(gap)
    del gap.book[("PE", 25900.0)]  # a sold leg without a quote
    run = ShadowRun(ShadowBook(None), None)
    drive(run, gap, at(15, 19, EVE), at(15, 21, EVE), closes(26012.4))
    assert run.book.records[0]["note"] == "no quote for the 25900 PE"
    wide = Desk(EXP)
    condor_book(wide)
    wide.book[("CE", 26100.0)] = (450.0, 449.0, 451.0)  # a credit wider than the 400 between the strikes
    run = ShadowRun(ShadowBook(None), None)
    drive(run, wide, at(15, 19, EVE), at(15, 21, EVE), closes(26012.4))
    assert "outside 0 to 400" in run.book.records[0]["note"]
    desk = Desk(EXP)
    wing_book(desk, 30.0, 12.0)
    desk.fail = True
    run = ShadowRun(ShadowBook(None), None)
    drive(run, desk, at(12, 1, EXP), at(12, 1, EXP, 4), closes(26030.0), step=1)
    assert run.positions == [] and f"wing_ratio:{EXP}:720" not in run.decided  # asked again within its bar
    desk.fail = False
    drive(run, desk, at(12, 1, EXP, 6), at(12, 1, EXP, 6), closes(26030.0))
    (pos,) = run.positions
    assert pos["in_at"] == at(12, 1, EXP, 6) and not run.failed
    drive(run, desk, at(12, 3, EXP), at(12, 3, EXP), closes(26030.0))  # back after the second look's window
    assert pos["state"] == "open" and pos["notes"] == [
        "no second look a minute after the fill: the app was not running then"]
    wing = run.view(at(12, 4, EXP))["experiments"][0]
    assert "(t+0) (z +1.70 at the 12:00 bar). Exit at 12:46" in wing["open"][0]["text"]
    assert wing["last_check"]["detail"] == "z +1.70" and wing["last_check"]["action"] == "bought"
    drive(run, desk, at(12, 48, EXP), at(12, 49, EXP), closes(26030.0))  # the app was away at the 12:46:06 exit
    (row,) = run.book.records
    assert row["out_at"] == at(12, 48, EXP) and "exit priced 114 s after its moment" in row["notes"][-1]
    # no second look a minute after the fill: no backtest-equivalent result, and none guessed
    assert row["pnl"]["t60"]["net_last"] is None is run.checks[-1]["net_last_t60"]
    assert run.view(at(13, 0, EXP))["experiments"][0]["t60"]["n"] == 0
    assert len([c for c in run.checks if c["action"] == "missed"]) == 9  # the 12:05 to 12:45 bars
