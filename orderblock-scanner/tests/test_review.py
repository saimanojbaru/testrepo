"""The Research tab: the per-trade audit from journal rows, factor slices against hand-computed numbers, verdicts,
missing option quotes (intent to treat), the option-cost decomposition and the CSV export."""

from __future__ import annotations

import csv
import io
import math
import re
from pathlib import Path

import pytest

from obscan.journal import Journal, day_name, option_result
from obscan.review import (
    BANNER,
    FACTORS,
    MIN_DAYS,
    MIN_TRADES,
    SLICE_COLUMNS,
    TRADE_COLUMNS,
    _cell,
    buckets,
    chance,
    export,
    option_gap,
    review_payload,
    review_text,
    slice_stats,
    slices,
    verdict,
)
from obscan.tradelog import DayLog, TradeIndex, trade_record
from tests.helpers import ts

ALERT_AT = ts(1, 13, 41)


def alert(at=ALERT_AT, symbol="SBIN", grade="A", direction="bull", practice=False, option=True, risk_bps=100.0):
    opt = {"key": "NSE_FO|7", "label": "SBIN 27 JAN 100 CE", "kind": "CE", "strike": 100.0, "expiry": "27 Jan",
           "expiry_ts": ts(26, 15, 30), "expiry_today": False, "lot": 100, "bid": 2.0, "ask": 2.04, "mid": 2.02,
           "spread_pct": 1.98, "iv": 18.0, "cost_r": 0.25, "risk_lot": 1000, "delta": 0.5, "theta_day": -480,
           "vega_lot": 50, "practice": practice} if option else None
    return {"symbol": symbol, "ts": at, "kind": "zone_touched", "plan": f"Grade {grade} · stop 99.00",
            "grade": grade, "tier": "high", "why": "costs exceed the edge", "direction": direction, "zone_id": "z",
            "tf": 1, "entry": 100.0, "stop": 99.0 if direction == "bull" else 101.0,
            "target": 102.0 if direction == "bull" else 98.0, "risk_bps": risk_bps,
            "checks": {"time": True, "tf_low": True, "vwap": True, "room": None, "fresh": True},
            "practice": practice, "costs": {"edge_r": 0.146, "rows": {"options": {"cost_r": 0.25, "net_r": -0.104}}},
            "option": opt, "impact": [], "events": []}


def outcome(at=ALERT_AT, r=0.4, kind="timeout", symbol="SBIN", held=104, best=1.4, worst=-0.3):
    return {"alert_ts": at, "exit_ts": at + held * 60, "symbol": symbol, "r": r, "outcome": kind,
            "exit_price": 100.4, "mfe_r": best, "mae_r": worst, "mfe_ts": at + 32 * 60, "held_min": held}


def trade(r, day, symbol, option_r=None, control=None, grade="A", outcome_kind=None, **kw):
    at = ts(day, 13, 41)
    result = None if option_r is None else {"r": option_r, "risk_lot": 1000, "lot": 100}
    kind = outcome_kind or ("win" if r >= 2 else "loss" if r <= -1 else "timeout")
    return trade_record(alert(at, symbol, grade, **kw), outcome(at, r, kind, symbol), None, result,
                        None if control is None else {"n": 3, "mean_r": control, "rs": [], "days": []})


# ----- the per-trade audit, round-tripped through the journal ------------------------------------------------
def journal_rows(tmp_path):
    """One plan's five rows, written the way the runtime writes them."""
    j = Journal(tmp_path)
    a = alert()
    entry = {"bid": 2.0, "ask": 2.04, "ltp": 2.02, "spread": 0.04, "at": ALERT_AT + 4, "iv": 18.3}
    out = outcome()
    result = option_result(a, entry, 2.3, 0.06, out, exit_iv=17.1)
    j.write("alert", ALERT_AT, a)
    j.write("option_entry", ALERT_AT + 4, {"alert_ts": ALERT_AT, "symbol": "SBIN", "grade": "A", "key": "NSE_FO|7",
                                           **entry, "practice": False})
    j.write("outcome", out["exit_ts"], out)
    j.write("option_outcome", out["exit_ts"], result)
    j.write("control", ALERT_AT, {"alert_ts": ALERT_AT, "symbol": "SBIN", "n": 4, "rs": [2.0, -1.0, -1.0, 0.2],
                                  "days": [1, 2, 3, 4], "mean_r": 0.05})
    return j, result


def test_a_trade_round_trips_from_journal_rows_to_the_audit(tmp_path):
    j, result = journal_rows(tmp_path)
    trades = TradeIndex(j).trades("9999-01-01")
    log = DayLog()
    log.load(j.read(day_name(ALERT_AT)))
    assert log.trades() == trades  # the Board's memory and the Research index agree
    view = review_payload(trades)["trades"][0]
    assert view["symbol"] == "SBIN" and view["time"] == "13:41" and view["side"] == "CE"
    assert view["entry"] == {"time": "13:41", "ask": 2.04, "spread": 0.04, "spread_pct": 1.98, "iv": 18.3}
    assert view["exit"] == {"time": "15:25", "bid": 2.3, "spread": 0.06, "reason": "the clock (120 minutes or 15:25)",
                            "iv": 17.1}
    assert view["stock_r"] == 0.4 and view["option_r"] == result["r"] and view["outcome"] == "timeout"
    assert view["iv"] == {"alert": 18.0, "entry": 18.3, "exit": 17.1}
    assert view["paid"]["spread_rupees"] == pytest.approx(5.0) and view["paid"]["charges"] == result["charges"]
    assert view["checks"]["tf_low"] is True and view["contract"] == "SBIN 27 JAN 100 CE"
    assert view["expected"]["text"] == ("grade A: +0.15R before costs (measured); options costs 0.25R here (est.), "
                                        "so -0.10R expected after costs (est.); stop 99.00, 2R target 102.00.")
    assert view["happened"]["text"] == ("Best +1.40R at 14:13, then faded; worst -0.30R; out on time at 15:25 "
                                        "at +0.40R (104 min in).")
    assert view["control"]["mean_r"] == 0.05 and view["control"]["edge_r"] == pytest.approx(0.35)
    assert view["gap"]["gap_r"] == pytest.approx(0.4 - result["r"], abs=1e-3)


def test_the_story_of_a_win_a_loss_and_a_plan_not_followed():
    win = review_payload([trade(2.0, 1, "SBIN", outcome_kind="win")])["trades"][0]["happened"]["text"]
    assert win == "Reached the 2R target at 15:25 (104 min in); worst on the way -0.30R."
    loss = review_payload([trade(-1.0, 1, "SBIN", outcome_kind="loss")])["trades"][0]["happened"]["text"]
    assert loss == "Stopped at 15:25 (104 min in); best before that +1.40R at 14:13."
    held = trade_record(alert(), outcome(best=0.6, r=0.4))
    assert "and held near it" in review_payload([held])["trades"][0]["happened"]["text"]
    open_one = trade_record(alert())
    payload = review_payload([open_one])
    assert payload["finished"] == 0 and payload["unfinished"] == 1 and payload["trades"] == []


# ----- the cost of the option expression -------------------------------------------------------------------
def test_the_option_gap_adds_up_to_the_options_r():
    # c = 0.25: one stock R is 0.8 R of the option. Spread (1.0 at each quote) and charges of 100 a lot are 0.1R each.
    linear = trade_record(alert(), outcome(r=2.0, kind="win", held=60), None,
                          {"r": 1.4, "risk_lot": 1000, "lot": 100, "entry_spread": 1.0, "exit_spread": 1.0,
                           "charges": 100.0})
    gap = option_gap({**linear, "option": {**linear["option"], "theta_day": None, "vega_lot": None}})
    assert gap["gap_r"] == pytest.approx(0.6)
    assert gap["parts"] == {"stock_move": 1.6, "spread": -0.1, "charges": -0.1, "time_decay": None,
                            "iv_change": None, "other": 0.0}
    full = trade_record(alert(), outcome(r=2.0, kind="win", held=60), None,
                        {"r": 1.3, "risk_lot": 1000, "lot": 100, "entry_spread": 1.0, "exit_spread": 1.0,
                         "charges": 100.0, "entry_iv": 18.0, "exit_iv": 17.0})
    parts = option_gap(full)["parts"]
    assert parts["time_decay"] == pytest.approx(-480 * 60 / 1440 / 1000)   # -0.02
    assert parts["iv_change"] == pytest.approx(-0.05)                      # vega 50 a point, one point lower
    assert sum(v for v in parts.values()) == pytest.approx(1.3, abs=1e-3)
    assert option_gap(trade(1.0, 1, "SBIN")) is None                        # no option result: no gap
    bare = option_gap(trade_record(alert(option=False), outcome(), None, {"r": 0.1}))
    assert bare["gap_r"] == pytest.approx(0.3) and bare["parts"] is None


# ----- slices against hand-computed numbers ----------------------------------------------------------------
def test_slice_mean_and_two_way_se_match_a_hand_computation():
    # Four trades, each its own day and stock: the two-way SE is the ordinary one, sqrt(sum e^2 / (n-1) / n).
    rs = [1.0, -1.0, 2.0, 0.0]
    s = slice_stats([trade(r, d + 1, f"S{d}") for d, r in enumerate(rs)])
    assert s["stock"]["mean"] == 0.5 and s["stock"]["se"] == pytest.approx(math.sqrt(5 / 3 / 4), abs=1e-4)
    # Two days, two stocks, +1 and -1 split by day: day sums are +2 and -2, so the day-clustered variance is
    # (4 + 4) x 2/1 / 16 = 1; stock sums are 0, cells are singletons (1/3): two-way = max(1 + 0 - 1/3, 1, 0) = 1.
    grid = [trade(1.0, 1, "A"), trade(1.0, 1, "B"), trade(-1.0, 2, "A"), trade(-1.0, 2, "B")]
    g = slice_stats(grid)
    assert g["stock"]["mean"] == 0.0 and g["stock"]["se"] == pytest.approx(1.0)
    assert g["hit"] == 0.0 and g["days"] == 2 and g["n"] == 4


def test_slices_cut_every_factor_in_a_fixed_order():
    trades = [trade(2.0, 1, "SBIN", grade="B", risk_bps=12.0), trade(-1.0, 2, "INFY", risk_bps=60.0,
                                                                     direction="bear")]
    by = {f: [s["key"] for s in slices(trades, f)] for f in FACTORS}
    assert by["grade"] == ["A", "B"] and by["stop"] == ["0-15 bps", "50+ bps"] and by["bias"] == ["long", "short"]
    assert by["hour"] == ["13:00-14:00"] and by["iv"] == ["15-20%"] and by["spread"] == ["1-2%"]
    assert by["expiry"] == ["no"] and set(by["stock"]) == {"SBIN", "INFY"}
    b = buckets(trade_record(alert(option=False)))
    assert b["iv"] == "no quote" and b["spread"] == "no quote"
    assert buckets(trade_record(alert(at=ts(26, 13, 41), option=False)))["expiry"] == "yes"  # the calendar's


def test_verdicts_say_how_far_from_zero_and_never_judge_too_few():
    few = {"n": MIN_TRADES - 1, "days": 9, "mean": 1.0, "se": 0.1}
    assert verdict(few) == "too few trades to say"
    assert verdict({**few, "n": 40, "days": MIN_DAYS - 1}) == "too few trades to say"
    assert verdict({"n": 40, "days": 9, "mean": 0.05, "se": 0.1}) == "consistent with zero"
    assert verdict({"n": 40, "days": 9, "mean": -0.15, "se": 0.1}).startswith("negative estimate, 1-2 SE")
    assert verdict({"n": 40, "days": 9, "mean": 0.25, "se": 0.1}) == "positive estimate, beyond 2 SE"
    assert verdict({"n": 12, "days": 9, "mean": 0.25, "se": 0.1}) == "positive estimate, beyond 2 SE (under 30 trades)"
    assert verdict({"n": 40, "days": 9, "mean": 0.25, "se": 0.0}) == "too few trades to say"


def test_the_tab_counts_the_verdicts_chance_alone_would_give():
    factors = [{"slices": [{"verdict": "consistent with zero"}] * 30 + [{"verdict": "too few trades to say"}] * 5}]
    c = chance(factors)
    assert c["judged"] == 30 and c["beyond_1se"] == pytest.approx(9.5) and c["beyond_2se"] == pytest.approx(1.4)
    assert chance([{"slices": []}])["text"] == "No slice has enough trades for a verdict yet."


def test_missing_option_quotes_show_intent_to_treat():
    # Ten trades over ten days; three have no option result (no quote at the entry or the exit).
    trades = [trade(r, d + 1, f"S{d % 4}", option_r=None if d in (2, 5, 8) else r - 0.2, control=0.0)
              for d, r in enumerate([2.0, -1.0, 0.5, -1.0, 2.0, -1.0, 0.3, -1.0, 2.0, -1.0])]
    s = slice_stats(trades)
    assert s["stock"]["n"] == 10 and s["option"]["n"] == 7 and s["coverage"] == 0.7
    assert s["net"]["n"] == 7  # with options, the result after costs is the option's own R
    assert "intent to treat" in s["note"] and "30% of these trades had no option quote" in s["note"]
    assert s["edge"]["n"] == 10 and s["edge"]["mean"] == pytest.approx(s["stock"]["mean"])
    full = slice_stats([trade(1.0, d + 1, "S", option_r=0.8) for d in range(4)])
    assert full["coverage"] == 1.0 and full["note"] is None


def test_futures_and_cash_are_judged_on_the_stock_less_the_cost_model():
    s = slice_stats([trade(1.0, 1, "SBIN"), trade(-1.0, 2, "INFY")], "futures", cost_bps=5.0)
    # 100 bps stops: 5 bps of costs is 0.05R, plus a futures tick each way at 100.00 (0.01 x 2 / 100 = 2 bps).
    assert s["net"]["mean"] == pytest.approx(0.0 - 0.07) and s["option"]["n"] == 0 and s["note"] is None


# ----- the whole payload, practice rows, the text and the export -----------------------------------------------
def test_the_payload_carries_the_banner_and_keeps_practice_apart():
    trades = [trade(2.0, 1, "SBIN"), trade(-1.0, 2, "INFY", practice=True)]
    real = review_payload(trades)
    assert real["banner"] == BANNER and real["finished"] == 1 and real["other_kind"] == 1
    assert BANNER == ("This tab is for research. The forward test is running. Changes to rules that make an alert end "
                      "the test. To act on what you see here, write a new registration and start a new test. "
                      "See docs/forward-test-protocol.md.")
    practice = review_payload(trades, practice=True)
    assert practice["finished"] == 1 and practice["trades"][0]["symbol"] == "INFY"
    assert [f["key"] for f in real["factors"]] == list(FACTORS)
    many = review_payload([trade(1.0, d % 20 + 1, "S") for d in range(30)], limit=5)
    assert len(many["trades"]) == 5 and many["trades"][0]["day"] >= many["trades"][-1]["day"]


def test_review_text_leads_with_the_banner():
    text = review_text(review_payload([trade(2.0, 1, "SBIN", option_r=1.5, control=0.1)]))
    assert text.startswith(BANNER)
    assert "Grade A: n=1, stock +2.00R; option +1.50R (100% priced); vs control +1.90R, target hit 100%" in text
    assert "No finished plan trade yet" in review_text(review_payload([]))


def test_the_export_is_csv_a_spreadsheet_cannot_mistake_for_formulas():
    payload = review_payload([trade(2.0, 1, "SBIN", option_r=1.5, control=0.1), trade(-1.0, 2, "=HYPERLINK(1)")])
    out = export(payload, "trades", "2026-12-14")
    assert out["filename"] == "obscan-research-trades-2026-12-14.csv" and out["mime"] == "text/csv"
    rows = list(csv.reader(io.StringIO(out["csv"])))
    assert rows[0] == TRADE_COLUMNS and len(rows) == 3
    assert rows[1][2] == "'=HYPERLINK(1)" and rows[2][2] == "SBIN" and rows[2][11] == "2.0"
    sl = list(csv.reader(io.StringIO(export(payload, "slices", "2026-12-14")["csv"])))
    assert sl[0] == SLICE_COLUMNS and sl[1][:3] == ["grade", "A", "2"]
    assert _cell("-0.5") == "-0.5" and _cell("+cmd") == "'+cmd" and _cell(None) == ""
    with pytest.raises(ValueError):
        export(payload, "everything", "2026-12-14")


WEB = Path(__file__).resolve().parent.parent / "obscan" / "web"


def _js_string(source: str, name: str) -> str:
    """A string constant of a web module, joined across its ``+`` lines."""
    match = re.search(rf"const {name} = ((?:\s*\+?\s*\"[^\"]*\")+);", source)
    assert match, f"{name} not found"
    return "".join(re.findall(r'"([^"]*)"', match.group(1)))


def test_the_research_screen_shows_the_registered_banner_word_for_word():
    """The page paints the payload's banner, and shows its own copy until the first read: the two must match."""
    assert _js_string((WEB / "review.js").read_text(encoding="utf-8"), "BANNER") == BANNER
    smoke = (Path(__file__).resolve().parent / "ui" / "smoke.cjs").read_text(encoding="utf-8")
    assert _js_string(smoke, "BANNER") == BANNER


def test_neither_new_screen_uses_a_trade_verb():
    words = re.compile(r"\b(buy|buying|bought|sell|selling|sold)\b", re.IGNORECASE)
    for name in ("board.js", "review.js", "news.js"):  # the News tab's own words; headlines are the outlets'
        text = (WEB / name).read_text(encoding="utf-8")
        visible = re.sub(r"//[^\n]*", "", text)  # comments may name the rule they keep
        assert not words.search(visible), (name, words.search(visible))
