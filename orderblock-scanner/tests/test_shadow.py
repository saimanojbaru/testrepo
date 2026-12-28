"""The shadow bucket: NIFTY's expiry calendar, each experiment's next window, and a record kept apart from the
registered forward test."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date

import pytest

from obscan import shadow
from obscan.calendar import nifty_expiry, session_before
from obscan.shadow import EXPERIMENTS, SHADOW_FILE, ShadowBook, next_window, read_shadow
from obscan.strategydesk import TRADES_FILE, StrategyDesk, shadow_view
from obscan.timeutil import day_start_utc


def day_of(y: int, m: int, d: int) -> int:
    return (date(y, m, d) - date(1970, 1, 1)).days


def at(hh: int, mm: int, day: int) -> int:
    return day_start_utc(day) + hh * 3600 + mm * 60


MON, TUE = day_of(2026, 12, 28), day_of(2026, 12, 29)


def test_niftys_expiry_is_the_tuesday_or_the_session_before_a_tuesday_holiday() -> None:
    assert nifty_expiry(MON) == TUE and nifty_expiry(TUE) == TUE
    assert nifty_expiry(TUE + 1) == day_of(2027, 1, 5)
    # Republic Day 2027 falls on a Tuesday: that week's expiry is Monday 25 Jan
    assert nifty_expiry(day_of(2027, 1, 20)) == day_of(2027, 1, 25)
    assert nifty_expiry(day_of(2027, 1, 26)) == day_of(2027, 2, 2)  # the holiday itself: the next week's
    assert session_before(TUE) == MON and session_before(MON) == day_of(2026, 12, 24)  # over Christmas


def test_each_experiment_has_its_next_window_before_and_after_it_passes() -> None:
    fly, wing = EXPERIMENTS["iron_fly"], EXPERIMENTS["wing_ratio"]
    assert next_window(fly, at(13, 30, MON)) == (at(15, 20, MON), at(15, 21, MON), TUE)  # today: the expiry's eve
    assert next_window(fly, at(15, 20, MON))[0] == at(15, 20, MON)  # still open through 15:20
    assert next_window(fly, at(15, 21, MON))[:2] == (at(15, 20, day_of(2027, 1, 4)), at(15, 21, day_of(2027, 1, 4)))
    assert next_window(wing, at(13, 30, MON)) == (at(13, 0, TUE), at(14, 51, TUE), TUE)
    assert next_window(wing, at(14, 51, TUE))[2] == day_of(2027, 1, 5)
    assert all(e.pending for e in EXPERIMENTS.values())  # the research thread's rules are still to come


def test_the_tab_shows_each_experiment_pending_with_its_window() -> None:
    view = shadow_view(ShadowBook(None), at(13, 30, MON))
    by = {e["key"]: e for e in view["experiments"]}
    assert by["iron_fly"]["window"] == "28 Dec 15:20" and by["iron_fly"]["expiry"] == "29 Dec"
    assert by["wing_ratio"]["window"] == "29 Dec 13:00-14:50" and not by["wing_ratio"]["live"]
    assert all(e["pending"] and "Rules pending" in e["note"] and e["n"] == 0 for e in by.values())
    assert "never counted" in view["note"]
    assert shadow_view(ShadowBook(None), at(13, 30, TUE))["experiments"][0]["live"]  # the wing ratio is open


def test_a_pending_experiment_cannot_trade_and_one_with_rules_keeps_its_own_file(tmp_path, monkeypatch) -> None:
    book = ShadowBook(tmp_path)
    with pytest.raises(ValueError, match="no rules yet"):
        book.add({"experiment": "iron_fly", "day": MON, "net_bps": 12.0})
    ruled = replace(EXPERIMENTS["iron_fly"], rules="sell ATM straddle, buy 200-point wings")
    monkeypatch.setitem(shadow.EXPERIMENTS, "iron_fly", ruled)
    stored = book.add({"experiment": "iron_fly", "day": MON, "net_bps": 12.0})
    assert stored["bucket"] == "shadow" and stored["rules_fingerprint"] == ruled.fingerprint()
    assert ruled.fingerprint() != EXPERIMENTS["wing_ratio"].fingerprint()
    assert not (tmp_path / TRADES_FILE).exists()  # never the registered record
    again = ShadowBook(tmp_path)
    again.load()
    assert again.records == [stored]
    (row,) = shadow_view(again, at(13, 30, MON))["experiments"][1:]
    assert (row["key"], row["n"], row["mean_bps"], row["older_rules"]) == ("iron_fly", 1, 12.0, 0)
    blocked = ShadowBook(tmp_path / "blocked")
    (tmp_path / "blocked").write_text("a file, not a folder")
    assert blocked.add({"experiment": "iron_fly", "net_bps": 1.0})["bucket"] == "shadow"  # kept in memory


def test_the_two_records_never_mix(tmp_path) -> None:
    registered_row = {"rule": "gap_fade", "symbol": "AAA", "day": TUE, "side": 1, "net_bps": 40.0, "checked": True}
    shadow_row = {"bucket": "shadow", "experiment": "iron_fly", "rule": "iron_fly", "day": TUE, "net_bps": 900.0,
                  "checked": True}
    both = json.dumps(registered_row) + "\n" + json.dumps(shadow_row) + "\nnot json\n"
    (tmp_path / TRADES_FILE).write_text(both)
    (tmp_path / SHADOW_FILE).write_text(both)
    d = StrategyDesk(tmp_path, lambda price: 17.0)
    d.load(at(9, 0, TUE))
    assert [r["rule"] for r in d.records] == ["gap_fade"]  # the registered tally never reads a shadow row
    assert [r["experiment"] for r in d.shadow.records] == ["iron_fly"]  # and the shadow bucket only its own
    assert list(read_shadow(tmp_path / "missing.jsonl")) == []
