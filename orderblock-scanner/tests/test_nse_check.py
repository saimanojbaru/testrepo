"""scripts/nse_check.py: the app's 1-minute candles and corporate actions against NSE's official record, as Claude's
NSE connectors return it (the answers below copy the connectors' shapes)."""

from __future__ import annotations

import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

from obscan.calendar import corporate_actions, parse_events
from tests.helpers import ts

ROOT = Path(__file__).resolve().parent.parent
DAY0, DAY1 = "2026-01-01", "2026-01-02"  # tests.helpers' day 0 and day 1, IST


def load_script():
    spec = importlib.util.spec_from_file_location("nse_check_script", ROOT / "scripts" / "nse_check.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


nse = load_script()


def minutes() -> dict[str, list[list[float | None]]]:
    """SBIN over two sessions and NIFTY over one, as replays and ``fetch`` write them: [ts, o, h, l, c, v, oi]."""
    return {
        "SBIN": [
            [ts(0, 9, 15), 100.0, 101.0, 99.5, 100.5, 1000, None],
            [ts(0, 15, 29), 100.5, 100.8, 100.2, 100.4, 500, None],
            [ts(1, 9, 15), 101.0, 102.0, 100.9, 101.5, 800, None],
            [ts(1, 15, 29), 101.6, 101.6, 101.6, 101.6, 3000, None],  # a flat print at the official close
        ],
        "NIFTY": [[ts(0, 9, 15), 25000.0, 25050.0, 24990.0, 25040.0, 0, None],
                  [ts(0, 15, 29), 25040.0, 25060.0, 25020.0, 25030.0, 0, None]],
    }


def bulk_quote() -> dict:
    """get_bulk_quote: the latest day for many symbols. NSE's high is its close, above every 1-minute trade."""
    return {"count": 1, "quotes": [{"symbol": "SBIN", "close": 101.2, "open": 100.0, "high": 101.2, "low": 99.5,
                                    "prev_close": 99.0, "volume": 1600, "date": DAY0}]}


def stock_history() -> dict:
    """get_stock_history: one symbol, day by day."""
    return {"symbol": "SBIN", "data": [{"symbol": "SBIN", "series": "EQ", "open": 101.0, "high": 102.0, "low": 100.9,
                                        "close": 101.6, "prevClose": 101.2, "volume": 3900, "date": DAY1}]}


def index_snapshot(low: float = 24990.0) -> dict:
    """get_index_snapshot: many indices on one day, by NSE's names."""
    return {"date": DAY0, "indices": [{"indexName": "Nifty 50", "open": 25000.0, "high": 25060.0, "low": low,
                                       "close": 25055.0, "pointsChange": 10.0, "date": DAY0},
                                      {"indexName": "India VIX", "open": 13.615, "high": 13.895, "low": 13.2125,
                                       "close": 13.38, "date": DAY0}]}


# ----- candles ----------------------------------------------------------------------------------------
def test_daily_folds_minutes_into_ist_sessions():
    days = nse.daily(minutes())
    first = days[("SBIN", DAY0)]
    assert (first["open"], first["high"], first["low"], first["close"], first["volume"]) == \
        (100.0, 101.0, 99.5, 100.4, 1500)
    assert days[("SBIN", DAY1)]["last"] == (101.6, 101.6, 101.6, 101.6)
    assert set(days) == {("SBIN", DAY0), ("SBIN", DAY1), ("NIFTY", DAY0)}


def test_nse_rows_reads_every_answer_shape_and_maps_index_names():
    history = {"index": "Nifty Bank", "data": [{"indexName": "Nifty Bank", "close": 62739.0, "date": DAY0}]}
    rows = [r for a in (bulk_quote(), stock_history(), index_snapshot(), history) for r in nse.nse_rows(a)]
    assert [(r["symbol"], r["date"]) for r in rows] == [("SBIN", DAY0), ("SBIN", DAY1), ("NIFTY", DAY0),
                                                        ("INDIAVIX", DAY0), ("BANKNIFTY", DAY0)]
    assert rows[-1]["open"] is None  # not published for this row: that level is not compared
    assert nse.nse_rows({"quotes": [{"symbol": "X", "date": DAY0}]}) == []  # no close, nothing to compare


def test_compare_explains_an_official_close_beyond_the_last_trades():
    result = nse.compare(nse.daily(minutes())[("SBIN", DAY0)], nse.nse_rows(bulk_quote())[0])
    assert result["open"] is True and result["low"] is True and result["high"] == "close"
    assert result["problems"] == []
    assert result["notes"] == ["NSE's high is its close 101.2, beyond the last trades (101.0)"]
    assert result["close_bp"] == pytest.approx((100.4 - 101.2) / 101.2 * 1e4, abs=0.05)
    assert result["volume_pct"] == pytest.approx((1500 - 1600) / 1600 * 100, abs=0.05)


def test_compare_flags_a_level_that_disagrees_and_notes_a_flat_auction_print():
    nifty = nse.daily(minutes())[("NIFTY", DAY0)]
    assert nse.compare(nifty, nse.nse_rows(index_snapshot())[0])["problems"] == []
    result = nse.compare(nifty, nse.nse_rows(index_snapshot(low=24980.0))[0])
    assert result["low"] is False and result["problems"] == ["low: 1-minute 24990.0, NSE 24980.0"]
    flat = nse.compare(nse.daily(minutes())[("SBIN", DAY1)], nse.nse_rows(stock_history())[0])
    assert flat["problems"] == [] and flat["close_bp"] == 0.0
    assert flat["notes"] == ["the last 1-minute candle is a flat print at the official close"]


def test_candles_command_summarises_and_fails_only_on_an_unexplained_level(tmp_path, capsys):
    mins, quote, snap, bad = (tmp_path / f"{n}.json" for n in ("m", "q", "s", "b"))
    mins.write_text(json.dumps(minutes()))
    quote.write_text(json.dumps(bulk_quote()))
    snap.write_text(json.dumps(index_snapshot()))
    bad.write_text(json.dumps(index_snapshot(low=24980.0)))
    assert nse.main(["candles", str(mins), str(quote), str(snap)]) == 0
    out = capsys.readouterr().out
    assert "2 symbol-days compared" in out and "open: 2 of 2 exact" in out
    assert "high: 1 of 2 exact, 1 at NSE's close beyond the last trades" in out
    assert f"{DAY0} SBIN: NSE's high is its close 101.2, beyond the last trades (101.0)" in out
    assert nse.main(["candles", str(mins), str(bad)]) == 1
    assert f"{DAY0} NIFTY: low: 1-minute 24990.0, NSE 24980.0" in capsys.readouterr().out
    empty = tmp_path / "e.json"
    empty.write_text(json.dumps({"quotes": []}))
    assert nse.main(["candles", str(mins), str(empty)]) == 1
    assert capsys.readouterr().out.strip() == "no symbol-day in both files"


# ----- corporate actions --------------------------------------------------------------------------------
def actions() -> list[dict]:
    """get_corporate_actions answers, purposes as NSE writes them."""
    return [
        {"symbol": "ANGELONE", "actions": [
            {"exDate": "2026-01-21", "actionType": "DIVIDEND", "purpose": "Interim Dividend - Rs 23 Per Share"},
            {"exDate": "2026-02-26", "actionType": "SPLIT", "adjustmentFactor": 0.1,
             "purpose": "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Re 1/- Per Share"}]},
        {"symbol": "VEDL", "actions": [{"exDate": "2026-04-30", "actionType": "OTHER", "purpose": "Demerger",
                                        "adjustmentFactor": 1.0}]},
        {"symbol": "TVSMOTOR", "actions": [{"exDate": "2025-08-25", "actionType": "BONUS", "adjustmentFactor": 0.2,
                                            "purpose": "Scheme Of Arrangement - Bonus Ncrps 4:1"}]},
        {"symbol": "NESTLEIND", "actions": [{"exDate": "2025-08-08", "actionType": "BONUS", "purpose": "Bonus 1:1"}]},
        {"symbol": "BAJAJ-AUTO", "actions": [{"exDate": "2026-06-24", "actionType": "OTHER", "purpose": "Buy Back"}]},
    ]


def test_calendar_lines_keep_splits_bonuses_and_demergers_only():
    lines, skipped = nse.calendar_lines(actions())
    assert lines == ["2025-08-08 NESTLEIND bonus 1:1", "2026-02-26 ANGELONE split 10:1", "2026-04-30 VEDL demerger"]
    assert skipped == ["2025-08-25 TVSMOTOR: Scheme Of Arrangement - Bonus Ncrps 4:1 "
                       "(preference shares; the equity price is unchanged)"]
    assert nse.calendar_lines(actions(), since=date(2026, 3, 1)) == (["2026-04-30 VEDL demerger"], [])


def test_calendar_lines_are_events_the_app_reads_as_corporate_actions():
    lines, _ = nse.calendar_lines(actions())
    cuts = corporate_actions(parse_events(lines), ["ANGELONE", "VEDL", "NESTLEIND", "TVSMOTOR", "BAJAJ-AUTO"])
    assert sorted(cuts) == ["ANGELONE", "NESTLEIND", "VEDL"]


def test_actions_command_prints_lines_and_what_it_skipped(tmp_path, capsys):
    paths = []
    for i, answer in enumerate(actions()):
        path = tmp_path / f"a{i}.json"
        path.write_text(json.dumps(answer))
        paths.append(str(path))
    assert nse.main(["actions", *paths, "--from", "2026-01-01"]) == 0
    assert capsys.readouterr().out.splitlines() == ["2026-02-26 ANGELONE split 10:1", "2026-04-30 VEDL demerger"]
    assert nse.main(["actions", paths[2], paths[4]]) == 0  # TVSMOTOR's preference shares, BAJAJ-AUTO's buyback
    assert capsys.readouterr().out.splitlines() == [
        "# no split, bonus or demerger in range",
        "# skipped: 2025-08-25 TVSMOTOR: Scheme Of Arrangement - Bonus Ncrps 4:1 "
        "(preference shares; the equity price is unchanged)"]
