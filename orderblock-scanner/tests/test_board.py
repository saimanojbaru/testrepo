"""The Board: classes, the fixed timeframe, the after-costs badge, the expiry-day cap, missing quotes and indices."""

from __future__ import annotations

import json
import re

from obscan.board import (
    CLASS_LABELS,
    EXPIRY_CAP,
    FOOTER,
    INDEX_LABEL,
    NO_QUOTE,
    BoardInputs,
    board_text,
    build_board,
    cost_verdict,
    enter_by,
    exit_by,
    row_text,
    setup_class,
    touch_class,
)
from obscan.evidence import EDGE_MARGIN_R
from obscan.insights import Check, Setup
from obscan.journal import PlanTracker
from obscan.models import BreakKind, Direction, Zone, ZoneState
from obscan.options import DELIVERY_NOTE
from obscan.tradelog import trade_record
from tests.helpers import ts

DAY = 1          # a Friday in the test calendar
EXPIRY = 26      # 2026-01-27: the month's last Tuesday, the stock options' expiry
CLOSE = 15 * 60 + 30


def zone(zid="Z1", direction=Direction.BULL, top=101.0, bottom=100.0, symbol="RELIANCE", tf=1):
    return Zone(zid, symbol, tf, direction, top, bottom, ts(DAY, 9, 30), ts(DAY, 9, 35), BreakKind.BOS,
                1.2, 0.3, 1.5, 0.2, False, True, ZoneState.FRESH, 0, 60)


def setup(symbol="RELIANCE", grade="A", state="in_zone", price=100.6, distance=0.0, zid="Z1"):
    z = zone(zid, symbol=symbol)
    checks = (Check("time", True), Check("tf_low", True), Check("vwap", True), Check("room", None),
              Check("fresh", True))
    return Setup(symbol, price, "bull", 3, ("5m structure up",), state, z, entry=100.6, stop=99.9, targets=(),
                 rr=None, target=102.0, checks=checks, grade=grade, distance_pct=distance)


def index_setup(symbol="NIFTY", price=24_200.0):
    support = Zone("S", symbol, 5, Direction.BULL, 24_150.0, 24_100.0, 0, 0, BreakKind.BOS, 1, 0, 1, 0, False, None)
    resistance = Zone("R", symbol, 15, Direction.BEAR, 24_320.0, 24_280.0, 0, 0, BreakKind.BOS, 1, 0, 1, 0, False, None)
    return Setup(symbol, price, "bull", 2, ("5m structure up", "above VWAP"), "index", support=support,
                 resistance=resistance)


def option(expiry_today=False, liquidity="ok", iv=18.0):
    return {"key": "NSE_FO|1", "label": "RELIANCE 30 DEC 100 CE", "kind": "CE", "strike": 100.0, "expiry": "27 Jan",
            "expiry_ts": ts(EXPIRY, 15, 30), "expiry_today": expiry_today, "lot": 500, "bid": 2.0, "ask": 2.04,
            "mid": 2.02, "spread_pct": 2.0, "liquidity": liquidity, "liquidity_why": "", "iv": iv, "cost_r": 0.09,
            "risk_lot": 520, "delta": 0.52, "gamma_1pct": 0.06, "theta_day": -310, "vega_lot": 40, "moneyness": "ATM",
            "practice": False, "at_entry": 2.31, "at_stop": 1.97, "at_target": 3.02}


def alert(at, grade="A", tier="critical", net=0.06, opt="default", symbol="RELIANCE", zid="Z1", why="covers costs"):
    priced = option() if opt == "default" else opt
    rows = {"options": {"cost_r": 0.09, "net_r": net}} if priced else {}
    return {"symbol": symbol, "ts": at, "kind": "zone_touched", "plan": f"Grade {grade}", "grade": grade, "tier": tier,
            "why": why, "direction": "bull", "zone_id": zid, "tf": 1, "entry": 100.6, "stop": 99.9, "target": 102.0,
            "risk_bps": 69.6, "checks": {"time": True, "tf_low": True, "vwap": True, "room": None, "fresh": True},
            "practice": False, "costs": {"edge_r": 0.146, "rows": rows}, "option": priced,
            "impact": [{"index": "NIFTY", "share": 0.09, "at_target": 3.1, "at_stop": -1.6}], "events": []}


def board(now, trades=(), setups=None, open_keys=frozenset(), quotes=None):
    return build_board(BoardInputs(now=now, setups=setups or {}, trades=list(trades), open_keys=open_keys,
                                   quotes=quotes or {}, close_min=CLOSE))


# ----- the fixed timeframe ---------------------------------------------------------------------------------
def test_the_entry_window_closes_exactly_one_minute_after_the_touch():
    touch = ts(DAY, 13, 41)  # the close of the 1-minute bar that touched
    assert enter_by(touch) == touch + 60
    t = trade_record(alert(touch))
    at_deadline = board(touch + 60, [t])["rows"][0]
    one_past = board(touch + 61, [t])["rows"][0]
    assert at_deadline["class"] == "actionable" and at_deadline["label"] == "Actionable (est.)"
    assert at_deadline["time"]["enter_text"] == "Enter by 13:42 (1 min after touch)"
    assert at_deadline["time"]["detected_text"] == "Detected 13:41 (bar close). Grade A."
    assert one_past["class"] == "expired" and one_past["time"]["seconds_left"] == 0
    early = board(touch - 1, [t])["rows"][0]  # a clock a second behind the bar's close
    assert early["class"] == "actionable" and early["time"]["seconds_left"] == 60


def test_exit_by_is_the_forward_tests_own_deadline():
    tracker = PlanTracker(close_min=CLOSE)
    for touch in (ts(DAY, 10, 0), ts(DAY, 13, 41), ts(DAY, 15, 20)):
        tracker.watch({**alert(touch), "symbol": f"S{touch}"})
        deadline = tracker.open[f"S{touch}"][0].deadline
        assert exit_by(touch, CLOSE) == deadline
    assert exit_by(ts(DAY, 10, 0), CLOSE) == ts(DAY, 12, 0)       # 120 minutes
    assert exit_by(ts(DAY, 13, 41), CLOSE) == ts(DAY, 15, 25)     # the square-off comes first
    row = board(ts(DAY, 13, 41), [trade_record(alert(ts(DAY, 13, 41)))])["rows"][0]
    assert row["time"]["exit_text"].startswith("Exit by 15:25 (15:25 square-off)")


# ----- the after-costs badge: the card's three states ------------------------------------------------------
def test_the_after_costs_badge_has_the_cards_three_states():
    assert cost_verdict(-0.01)["text"] == "Negative after costs (est.)"
    assert cost_verdict(-0.004)["state"] == "no_edge"    # rounds to -0.00, as the card's Math.round does
    assert cost_verdict(-0.005)["state"] == "no_edge"    # Math.round(-0.5) is -0
    assert cost_verdict(-0.0051)["state"] == "negative"
    assert cost_verdict(0.0)["text"] == "No clear edge after costs (est.)"
    assert cost_verdict(EDGE_MARGIN_R)["state"] == "no_edge"
    assert cost_verdict(EDGE_MARGIN_R + 0.001)["text"] == "Covers costs here (est., unproven)"
    assert cost_verdict(None)["text"] == "Options not priced: no quote"
    assert cost_verdict(None, "futures")["text"] == "Futures not priced"


# ----- the classes -----------------------------------------------------------------------------------------
def test_only_a_critical_grade_a_touch_inside_its_window_is_actionable():
    now = ts(DAY, 13, 41, 30)
    touch = ts(DAY, 13, 41)
    assert touch_class("A", "critical", now, touch, CLOSE, expiry_day=False) == "actionable"
    assert touch_class("A", "high", now, touch, CLOSE, expiry_day=False) == "watch"
    assert touch_class("B", "critical", now, touch, CLOSE, expiry_day=False) == "context"
    assert touch_class("C", "low", now, touch, CLOSE, expiry_day=False) == "context"
    assert touch_class("A", "critical", now, touch, CLOSE, expiry_day=True) == "watch"
    assert touch_class("A", "critical", touch + 61, touch, CLOSE, expiry_day=False) == "expired"
    late = ts(DAY, 15, 24)
    assert touch_class("A", "critical", ts(DAY, 15, 25), late, CLOSE, expiry_day=False) == "expired"  # 15:25 passed
    assert setup_class("A") == "watch" and setup_class("B") == "context" and setup_class("C") == "context"


def test_the_expiry_day_caps_at_watch_with_the_delivery_warning():
    touch = ts(EXPIRY, 13, 41)
    t = trade_record(alert(touch, opt=option(expiry_today=True)))
    row = board(touch + 30, [t])["rows"][0]
    assert row["class"] == "watch" and EXPIRY_CAP in row["caps"] and row["warning"] == DELIVERY_NOTE
    assert any(DELIVERY_NOTE in line for line in row_text(row))
    # Without a quote, the calendar's monthly expiry still caps it.
    bare = board(touch + 30, [trade_record(alert(touch, opt=None, tier="critical"))])["rows"][0]
    assert bare["class"] == "watch" and bare["warning"] == DELIVERY_NOTE


def test_a_watch_row_says_why_it_is_not_actionable():
    touch = ts(DAY, 13, 41)
    why = "grade A plan touched its zone; est. +0.02R after options costs is within the margin of error"
    row = board(touch + 10, [trade_record(alert(touch, tier="high", net=0.02, why=why))])["rows"][0]
    assert row["class"] == "watch" and row["verdict"]["text"] == "No clear edge after costs (est.)"
    assert f"  Why not Actionable: {why}" in row_text(row)


def test_without_a_quote_the_row_keeps_the_stock_plan_and_says_so():
    touch = ts(DAY, 13, 41)
    row = board(touch + 10, [trade_record(alert(touch, opt=None, tier="high"))])["rows"][0]
    assert row["option"] is None and row["option_note"] == NO_QUOTE
    assert row["plan"] == {"entry": 100.6, "stop": 99.9, "target": 102.0, "rr": 2.0, "risk_bps": 69.6}
    assert row["verdict"]["state"] == "unpriced" and row["side"] == "CE"
    assert row_text(row)[0] == f"[Watch] RELIANCE CE · {NO_QUOTE} · grade A"


def test_setups_near_their_zone_are_watch_for_grade_a_and_context_otherwise():
    now = ts(DAY, 13, 30, 20)
    setups = {"RELIANCE": setup(), "TCS": setup("TCS", "B", "approaching", 101.2, 0.2, "Z2"),
              "INFY": setup("INFY", "A", "extended", 103.0, 1.5, "Z3")}
    rows = {r["symbol"]: r for r in board(now, setups=setups, quotes={"RELIANCE": option()})["rows"]}
    assert set(rows) == {"RELIANCE", "TCS"}  # extended is not near enough to be on the board
    rel = rows["RELIANCE"]
    assert rel["class"] == "watch" and rel["source"] == "setup" and rel["tier"] in ("critical", "high")
    assert rel["tier_basis"] == "if a bar closed in the zone now"
    assert rel["time"]["enter_text"] == "Enter by: 1 min after a bar closes in the zone"
    assert rel["time"]["exit_text"].startswith("If touched now: exit by 15:25")
    assert rel["option"]["delta"] == 0.52 and rel["option"]["theta_day"] == -310
    assert rows["TCS"]["class"] == "context" and rows["TCS"]["tier"] is None
    assert rows["TCS"]["option_note"] == NO_QUOTE  # the option watch did not price it


def test_a_touched_zone_is_one_row_not_two():
    now = ts(DAY, 13, 41, 20)
    t = trade_record(alert(ts(DAY, 13, 41)))
    rows = board(now, [t], setups={"RELIANCE": setup()})["rows"]
    assert [r["source"] for r in rows] == ["touch"]


def test_indices_get_levels_only_never_a_contract():
    rows = board(ts(DAY, 13, 30), setups={"NIFTY": index_setup()})["rows"]
    row = rows[0]
    assert row["class"] == "context" and row["source"] == "index" and row["side"] is None
    assert "option" not in row and "plan" not in row and row["level_label"] == INDEX_LABEL
    assert row["levels"]["below"]["kind"] == "demand" and row["levels"]["above"]["kind"] == "supply"
    text = " ".join(row_text(row))
    assert INDEX_LABEL in text and not re.search(r"\b(CE|PE)\b", text)


def test_expired_rows_show_the_trade_the_protocol_took():
    touch = ts(DAY, 13, 41)
    won = trade_record(alert(touch), outcome={"exit_ts": ts(DAY, 14, 2), "r": 2.0, "outcome": "win"},
                       result={"r": 1.41})
    still = trade_record(alert(touch + 60, symbol="TCS", zid="Z2"))
    lost = trade_record(alert(touch + 120, symbol="INFY", zid="Z3"))
    rows = {r["symbol"]: r for r in board(ts(DAY, 14, 10), [won, still, lost],
                                          open_keys=frozenset({("TCS", touch + 60)}))["rows"]}
    assert rows["RELIANCE"]["result"]["text"] == ("Closed 14:02 at the 2R target: +2.00R on the stock; "
                                                  "option +1.41R at the quotes")
    assert rows["TCS"]["result"]["status"] == "open"
    assert rows["INFY"]["result"]["status"] == "not_followed"
    assert {r["class"] for r in rows.values()} == {"expired"}


def test_after_the_square_off_setups_leave_and_touches_expire():
    late = board(ts(DAY, 15, 25), [trade_record(alert(ts(DAY, 14, 59)))], setups={"RELIANCE": setup(zid="Z9")})
    assert late["session"] == "after 15:25" and [r["class"] for r in late["rows"]] == ["expired"]
    assert board(ts(DAY, 9, 0), setups={"RELIANCE": setup()})["session"] == "pre-open"


def test_rows_rank_actionable_watch_context_then_expired_newest_first():
    now = ts(DAY, 13, 50, 30)
    trades = [trade_record(alert(ts(DAY, 13, 50))),                                    # actionable
              trade_record(alert(ts(DAY, 13, 50), symbol="TCS", zid="T", tier="high")),  # watch
              trade_record(alert(ts(DAY, 13, 0), symbol="INFY", zid="I")),             # expired, older
              trade_record(alert(ts(DAY, 13, 30), symbol="SBIN", zid="S"))]            # expired, newer
    setups = {"HDFCBANK": setup("HDFCBANK", "C", "approaching", 101.0, 0.3, "H"), "NIFTY": index_setup()}
    rows = board(now, trades, setups)["rows"]
    assert [(r["class"], r["symbol"]) for r in rows] == [
        ("actionable", "RELIANCE"), ("watch", "TCS"), ("context", "HDFCBANK"), ("context", "NIFTY"),
        ("expired", "SBIN"), ("expired", "INFY")]


def test_practice_rows_stay_off_a_real_session():
    t = trade_record({**alert(ts(DAY, 13, 41)), "practice": True})
    assert board(ts(DAY, 13, 41, 10), [t])["rows"] == []


def test_no_row_tells_anyone_to_buy_or_sell():
    now = ts(DAY, 13, 50, 30)
    trades = [trade_record(alert(ts(DAY, 13, 50))), trade_record(alert(ts(DAY, 13, 0), symbol="TCS", zid="T"),
                                                                   outcome={"exit_ts": ts(DAY, 13, 20), "r": -1.0,
                                                                            "outcome": "loss"},
                                                                   result={"r": None, "error": "no quote at the exit"})]
    setups = {"INFY": setup("INFY", "A", "approaching", 101.0, 0.2, "I"), "NIFTY": index_setup()}
    b = board(now, trades, setups, quotes={"INFY": option()})
    words = re.compile(r"\b(buy|buying|bought|sell|selling|sold)\b", re.IGNORECASE)
    assert not words.search(json.dumps(b)), words.search(json.dumps(b))
    assert not words.search(board_text(b, limit=20))
    assert set(CLASS_LABELS.values()) == {"Actionable (est.)", "Watch", "Context only", "Expired"}


def test_board_text_lists_the_rows_and_ends_with_the_footer():
    now = ts(DAY, 13, 41, 20)
    text = board_text(board(now, [trade_record(alert(ts(DAY, 13, 41)))], {"NIFTY": index_setup()}))
    assert text.splitlines()[-1] == FOOTER
    assert "[Actionable (est.)] RELIANCE CE 100 · 27 Jan · grade A" in text
    assert "Option (est.): ask 2.04, mid 2.02, IV 18%, spread 2.0%, delta +0.52, risk at stop ₹520/lot" in text
    assert "Plan (option, est., today's IV): entry 2.31, stop 1.97, 2R 3.02" in text  # the plan in option terms
    row = board(now, [trade_record(alert(ts(DAY, 13, 41)))])["rows"][0]
    assert (row["option"]["at_entry"], row["option"]["at_stop"], row["option"]["at_target"]) == (2.31, 1.97, 3.02)
    assert row["impact_text"].startswith("NIFTY +3.1 pts at target")  # the plan's effect on each index it is in
    assert "Enter by 13:42 (1 min after touch)" in text
    assert board_text(board(now)) == f"Board 13:41: nothing in or near a zone. {FOOTER}"


def test_board_text_keeps_whole_rows_and_the_footer_within_one_message():
    trades = [trade_record(alert(ts(DAY, 9, 30) + 60 * i, symbol=f"S{i:02d}", zid=f"Z{i}"),
                           outcome={"exit_ts": ts(DAY, 10, 0) + 60 * i, "r": -1.0, "outcome": "loss"})
              for i in range(40)]
    text = board_text(board(ts(DAY, 14, 30), trades), limit=40, max_chars=1500)
    lines = text.splitlines()
    assert len(text) <= 1500 and lines[-1] == FOOTER and lines[-2].endswith("more on the Board tab")
    heads = [i for i, line in enumerate(lines) if line.startswith("[Expired]")]
    assert heads  # each row shown is whole: its head, then its verdict with what the protocol's trade did
    assert all(lines[i + 1].startswith("  Negative after costs (est.)") or
               lines[i + 1].startswith(("  Covers costs", "  No clear edge")) for i in heads)
    assert all("Closed 10:" in lines[i + 1] for i in heads)
