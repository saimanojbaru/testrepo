"""scripts/profile_study.py: the exits, the expiry calendar, the contrast and the profile caps, on made-up data."""

from __future__ import annotations

import importlib.util
from datetime import date
from pathlib import Path

import pytest

from tests.helpers import bar, ts

ROOT = Path(__file__).resolve().parent.parent


def load_script():
    spec = importlib.util.spec_from_file_location("profile_study_script", ROOT / "scripts" / "profile_study.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


study = load_script()


def minutes(path: list[tuple[float, float, float, float]], hh: int = 13, mm: int = 30) -> list:
    """One-minute bars from ``hh:mm`` IST, one (open, high, low, close) each."""
    start = ts(0, hh, mm)
    return [bar(start + 60 * i, o, h, lo, c, tf=1) for i, (o, h, lo, c) in enumerate(path)]


# a bull plan: entry 100 at the first bar's close, stop 99 (1R = 1.0)
FLAT = (100.0, 100.1, 99.9, 100.0)


def test_break_even_exit_scratches_a_trade_that_came_back():
    bars = minutes([FLAT, (100.0, 101.2, 100.0, 101.0), (101.0, 101.0, 99.95, 100.2), (100.2, 100.6, 100.1, 100.5)])
    _, r = study.simulate(bars, 0, True, 100.0, 99.0, 2.0, True)
    assert r == pytest.approx(0.0)  # +1R reached, then back to the entry: out flat, not at the stop
    _, r2 = study.simulate(bars, 0, True, 100.0, 99.0, 2.0, False)
    assert r2 == pytest.approx(0.5)  # the tested 2R plan stays in and ends at the last close


def test_break_even_moves_the_stop_from_the_next_minute_only():
    # the minute that reaches +1R also dips under the entry: the stop has not moved yet, so the trade stays in
    bars = minutes([FLAT, (100.0, 101.1, 99.98, 100.3), (100.3, 100.4, 98.9, 99.0)])
    _, r = study.simulate(bars, 0, True, 100.0, 99.0, 2.0, True)
    assert r == pytest.approx(0.0)  # out at the entry on the next minute, not at the old stop


def test_the_old_stop_counts_in_the_minute_that_reaches_one_r():
    # +1R and the stop in one minute: the stop is checked first, as in the tested simulator
    bars = minutes([FLAT, (100.0, 101.1, 98.9, 99.0)])
    assert study.simulate(bars, 0, True, 100.0, 99.0, 2.0, True)[1] == pytest.approx(-1.0)


def test_break_even_keeps_the_target_and_the_full_stop():
    win = minutes([FLAT, (100.0, 101.5, 100.0, 101.4), (101.4, 102.2, 101.3, 102.1)])
    assert study.simulate(win, 0, True, 100.0, 99.0, 2.0, True)[1] == pytest.approx(2.0)
    loss = minutes([FLAT, (100.0, 100.5, 98.8, 99.0)])
    assert study.simulate(loss, 0, True, 100.0, 99.0, 2.0, True)[1] == pytest.approx(-1.0)


def test_bear_break_even_mirrors_the_bull():
    bars = minutes([FLAT, (100.0, 100.0, 98.8, 99.0), (99.0, 100.05, 99.0, 99.8), FLAT])
    _, r = study.simulate(bars, 0, False, 100.0, 101.0, 2.0, True)
    assert r == pytest.approx(0.0)


def test_fixed_targets_are_the_tested_simulator():
    bars = minutes([FLAT, (100.0, 101.6, 99.9, 101.5), (101.5, 103.1, 101.4, 103.0)])
    assert study.simulate(bars, 0, True, 100.0, 99.0, 1.5, False)[1] == pytest.approx(1.5)
    assert study.simulate(bars, 0, True, 100.0, 99.0, 3.0, False)[1] == pytest.approx(3.0)


@pytest.mark.parametrize(("day", "expiry"), [
    (date(2025, 8, 25), date(2025, 8, 28)),   # Thursday expiries before September 2025
    (date(2025, 9, 1), date(2025, 9, 2)),     # Tuesday from the switch
    (date(2026, 1, 28), date(2026, 2, 3)),    # a Wednesday looks to the next Tuesday
])
def test_weekly_expiry_follows_the_switch(day, expiry):
    trading = {(day.toordinal() + k) for k in range(-10, 20)}
    days = {date.fromordinal(d).isoformat() for d in trading if date.fromordinal(d).weekday() < 5}
    assert study.weekly_expiry(day, days) == expiry


def test_expiry_rolls_back_over_a_holiday():
    days = {d.isoformat() for d in (date(2026, 3, 30), date(2026, 3, 31), date(2026, 4, 1))}  # no 2026-04-07
    days |= {date(2026, 4, 6).isoformat(), date(2026, 4, 8).isoformat()}
    assert study.weekly_expiry(date(2026, 4, 6), days) == date(2026, 4, 6)


def test_monthly_expiry_is_the_last_expiry_weekday():
    days = {date.fromordinal(date(2025, 1, 1).toordinal() + k).isoformat() for k in range(800)}
    assert study.monthly_expiry(2025, 6, days) == date(2025, 6, 26)   # last Thursday
    assert study.monthly_expiry(2025, 10, days) == date(2025, 10, 28)  # last Tuesday


def rows(values: list[tuple[int, str, float, bool]]) -> list[dict]:
    return [{"day": d, "symbol": s, "r": r, "flag": f} for d, s, r, f in values]


def test_contrast_is_the_difference_in_means():
    data = rows([(1, "A", 1.0, True), (2, "B", 2.0, True), (3, "C", 0.0, False), (4, "D", -1.0, False),
                 (5, "E", 1.5, True), (6, "F", 0.5, False)])
    out = study.contrast(data, lambda t: t["flag"], lambda t: t["r"])
    assert out["diff"] == pytest.approx(1.5 - (-0.5 / 3), abs=1e-4)  # rounded to 4 places
    assert out["se"] > 0 and out["z"] == pytest.approx(out["diff"] / out["se"], abs=0.01)
    assert out["n_with"] == 3 and out["n_without"] == 3


def test_contrast_needs_two_on_each_side():
    data = rows([(1, "A", 1.0, True), (2, "B", 2.0, False), (3, "C", 0.0, False)])
    assert study.contrast(data, lambda t: t["flag"], lambda t: t["r"])["diff"] is None


def trade(day: int, entry_ts: int, exit_ts: int, r: float) -> dict:
    return {"day": day, "entry_ts": entry_ts, "exit_ts[2R]": exit_ts, "r[2R]": r}


def test_caps_stop_new_trades_after_the_daily_count():
    day = [trade(1, 10 * i, 10 * i + 5, 0.5) for i in range(5)]
    taken = study.take(day, "careful", lambda t: t["r[2R]"], "2R")
    assert len(taken) == study.PROFILES["careful"]["max_trades"]


def test_day_stop_counts_only_trades_already_closed():
    day = [trade(1, 0, 50, -1.0), trade(1, 10, 20, -1.0), trade(1, 30, 40, -1.0), trade(1, 60, 70, 2.0)]
    taken = study.take(day, "bold", lambda t: t["r[2R]"], "2R")
    # at 30 only the trade closed at 20 counts (-1R); at 60 all three are closed (-3R): Bold stops there
    assert [t["entry_ts"] for t in taken] == [0, 10, 30]


def test_tested_profile_takes_everything():
    day = [trade(1, 10 * i, 10 * i + 5, -1.0) for i in range(9)]
    assert len(study.take(day, "tested", lambda t: t["r[2R]"], "2R")) == 9


def exits_row(**r: float) -> dict:
    return {f"r[{name}]": r.get(name, 0.0) for name in study.EXITS} | {"day": 1, "symbol": "A"}


def test_exit_rule_keeps_2r_when_nothing_else_holds_up():
    worse = [exits_row(**{"2R": 1.0, "1R": 0.0, "1.5R": 0.0, "3R": 0.0, "2R, stop to entry at +1R": 0.0})] * 3
    for profile in ("careful", "bold"):
        name, _ = study.choose_exit({"ho": worse, "oh": worse}, profile)
        assert name == "2R"


def test_exit_rule_picks_by_profile():
    same = [exits_row(**{"2R": 1.0, "1R": 1.0, "1.5R": 1.0, "3R": 1.0, "2R, stop to entry at +1R": 1.0}),
            exits_row(**{"2R": -1.0, "1R": -1.0, "1.5R": -1.0, "3R": -1.0, "2R, stop to entry at +1R": 0.0})]
    assert study.choose_exit({"ho": same, "oh": same}, "careful")[0] == "2R, stop to entry at +1R"
    assert study.choose_exit({"ho": same, "oh": same}, "bold")[0] == "3R"
    assert study.choose_exit({"ho": same, "oh": same}, "tested")[0] == "2R"
