"""Risk profiles (obscan.profiles) and the factor checklist (obscan.factors): what each profile takes, its caps, its
own exit, the buzz it gates, and the guards: no profile changes an alert's content or the forward test."""

from __future__ import annotations

import json

import pytest

from obscan.factors import FACTORS, INVENTORY, ContextBook, checklist, checklist_text, expand
from obscan.journal import Journal, PlanTracker
from obscan.priority import NotifyPrefs, Router
from obscan.profiles import PROFILE_KEYS, PROFILES, ProfileDesk, describe, record_text
from obscan.settings import NotifySettings, from_dict
from tests.helpers import bar, ts


def plan(hh: int, mm: int, tier: str = "critical", grade: str = "A", symbol: str = "SBIN", day: int = 0,
         entry: float = 100.0, stop: float = 99.0, cost_r: float = 0.05) -> dict:
    bull = stop < entry
    return {"ts": ts(day, hh, mm), "time": f"{hh:02d}:{mm:02d}", "symbol": symbol, "kind": "zone_touched",
            "direction": "bull" if bull else "bear", "grade": grade, "tier": tier, "plan": f"Grade {grade}",
            "entry": entry, "stop": stop, "target": entry + 2 * (entry - stop), "zone_id": f"{symbol}:{hh}{mm}",
            "checks": {"time": True, "tf_low": True, "vwap": True, "room": False, "fresh": True},
            "costs": {"rows": {"futures": {"cost_r": cost_r, "net_r": round(0.146 - cost_r, 3)}}}}


# ----- what each profile takes ---------------------------------------------------------------------------------
def test_careful_takes_only_critical_grade_a_plans():
    desk = ProfileDesk("careful", "futures")
    assert desk.judge(plan(13, 30))["profile"]["takes"]
    high = desk.judge(plan(13, 40, tier="high"))["profile"]
    assert not high["takes"] and "critical" in high["reason"] and high["gates"]
    medium = desk.judge(plan(13, 50, tier="medium"))["profile"]
    assert not medium["takes"] and "no edge" in medium["reason"]
    grade_b = desk.judge(plan(14, 0, grade="B", tier="low"))["profile"]
    assert not grade_b["takes"] and "grade-A plans only" in grade_b["reason"]


def test_tested_takes_what_the_tiers_send_and_never_gates():
    desk = ProfileDesk("tested", "futures")
    for tier, takes in (("critical", True), ("high", True), ("medium", False), ("low", False)):
        verdict = desk.judge(plan(13, 30, tier=tier))["profile"]
        assert verdict["takes"] is takes and verdict["gates"] is False
    assert desk.tracker is None  # its exit is the forward test's own


def test_bold_takes_the_tested_plans_but_never_a_cost_negative_one():
    desk = ProfileDesk("bold", "futures")
    assert desk.judge(plan(13, 30, tier="high"))["profile"]["takes"]
    assert not desk.judge(plan(13, 31, tier="medium"))["profile"]["takes"]
    assert PROFILES["bold"].tiers == PROFILES["tested"].tiers


def test_alerts_without_a_plan_pass_through_untouched():
    desk = ProfileDesk("careful", "futures")
    sweep = {"ts": ts(0, 13, 0), "symbol": "SBIN", "kind": "sweep", "tier": "low"}
    assert desk.judge(sweep) is sweep


# ----- caps ----------------------------------------------------------------------------------------------------
def test_careful_stops_after_two_trades_a_day_and_starts_again_tomorrow():
    desk = ProfileDesk("careful", "futures")
    verdicts = [desk.judge(plan(13, m, symbol=f"S{m}"))["profile"] for m in (30, 35, 40)]
    assert [v["takes"] for v in verdicts] == [True, True, False]
    assert "2 trades for today are taken" in verdicts[2]["reason"]
    assert verdicts[1]["trades_today"] == 2
    assert desk.judge(plan(13, 30, day=1))["profile"]["takes"]


def lose(desk: ProfileDesk, alert: dict) -> None:
    """The stock falls through the stop on the minute after the alert."""
    start = int(alert["ts"]) + 60
    desk.on_bar(bar(start, 100.0, 100.1, 98.5, 98.6, tf=1, symbol=alert["symbol"]))


def test_bold_stops_for_the_day_once_its_closed_trades_reach_minus_three_r():
    desk = ProfileDesk("bold", "futures")
    for i, m in enumerate((0, 10, 20)):
        a = plan(13, m, symbol=f"S{i}")
        assert desk.judge(a)["profile"]["takes"]
        lose(desk, a)
    assert desk.status()["closed_r"] == pytest.approx(-3.15)  # three -1R stops and 0.05R of costs each
    late = desk.judge(plan(13, 40, symbol="S9"))["profile"]
    assert not late["takes"] and "stops the day at -3R" in late["reason"]


def test_open_trades_do_not_count_toward_the_day_stop():
    desk = ProfileDesk("bold", "futures")
    for i in range(3):
        assert desk.judge(plan(13, i, symbol=f"S{i}"))["profile"]["takes"]  # none closed yet
    assert desk.status()["closed_r"] == 0.0 and desk.status()["open"] == 3


# ----- each profile's own exit ---------------------------------------------------------------------------------
def test_careful_scratches_a_trade_that_came_back_and_journals_it_apart(tmp_path):
    journal = Journal(tmp_path)
    desk = ProfileDesk("careful", "futures", journal)
    a = plan(13, 30)
    desk.judge(a)
    t0 = int(a["ts"])
    assert desk.on_bar(bar(t0 + 60, 100.0, 101.2, 99.9, 101.0, tf=1, symbol="SBIN")) == []   # +1R: stop to entry
    rows = desk.on_bar(bar(t0 + 120, 101.0, 101.0, 99.8, 99.9, tf=1, symbol="SBIN"))
    assert len(rows) == 1 and rows[0]["r"] == 0.0 and rows[0]["outcome"] == "breakeven"
    assert rows[0]["net_r"] == pytest.approx(-0.05) and rows[0]["stop"] == 99.0  # the plan's own stop is kept
    assert journal.rows("outcome") == []  # the forward test's rows are not the profile's
    saved = journal.rows("profile_outcome")
    assert len(saved) == 1 and saved[0]["profile"] == "careful" and saved[0]["exit"] == "2R, stop to entry at +1R"


def test_bold_holds_for_three_r():
    desk = ProfileDesk("bold", "futures")
    a = plan(13, 30)
    verdict = desk.judge(a)["profile"]
    assert verdict["exit"]["target"] == 103.0 and verdict["exit"]["break_even_at"] is None
    t0 = int(a["ts"])
    assert desk.on_bar(bar(t0 + 60, 100.0, 102.2, 99.9, 102.1, tf=1, symbol="SBIN")) == []  # 2R is not its exit
    rows = desk.on_bar(bar(t0 + 120, 102.1, 103.2, 102.0, 103.1, tf=1, symbol="SBIN"))
    assert rows[0]["r"] == 3.0 and rows[0]["outcome"] == "win"


def test_the_forward_test_tracker_has_no_break_even_unless_asked():
    alert = plan(13, 30)
    plain, moving = PlanTracker(), PlanTracker(break_even_r=1.0)
    t0 = int(alert["ts"])
    path = [bar(t0 + 60, 100.0, 101.2, 99.9, 101.0, tf=1, symbol="SBIN"),
            bar(t0 + 120, 101.0, 101.0, 98.9, 99.0, tf=1, symbol="SBIN")]
    plain.watch(alert)
    moving.watch(alert)
    done_plain = [r for b in path for r in plain.on_bar(b)]
    done_moving = [r for b in path for r in moving.on_bar(b)]
    assert done_plain[0]["r"] == -1.0 and done_plain[0]["outcome"] == "loss"
    assert done_moving[0]["r"] == 0.0


def test_a_restart_mid_session_keeps_the_days_caps_and_follows_open_trades(tmp_path):
    journal = Journal(tmp_path)
    first = ProfileDesk("careful", "futures", journal)
    a, b = plan(13, 30, symbol="AAA"), plan(13, 40, symbol="BBB")
    for alert in (a, b):
        journal.write("alert", alert["ts"], first.judge(alert))
    lose(first, a)  # AAA stopped out; BBB still open when the app stops
    rows = journal.read(journal.days()[-1])
    again = ProfileDesk("careful", "futures", journal)
    again.restore(rows, int(b["ts"]) + 300)
    assert again.status()["trades_today"] == 2 and again.status()["closed_r"] == pytest.approx(-1.05)
    assert again.status()["open"] == 1  # BBB, followed again from here
    third = again.judge(plan(13, 50, symbol="CCC"))["profile"]
    assert not third["takes"] and "2 trades for today are taken" in third["reason"]
    other = ProfileDesk("bold", "futures", journal)
    other.restore(rows, int(b["ts"]) + 300)
    assert other.status()["trades_today"] == 0  # Careful's trades are not Bold's


# ----- switching profile mid-session ---------------------------------------------------------------------------
def _runtime(tmp_path, profile: str = "careful"):
    from obscan.config import ScannerConfig
    from obscan.runtime import IdleFeed, Runtime

    rt = Runtime(IdleFeed(["AAA", "BBB", "CCC"]), ScannerConfig(), 0, journal=Journal(tmp_path))
    rt.set_instrument("futures", 500_000.0)
    rt.set_profile(profile, 1000.0)
    return rt


def test_switching_away_and_back_never_resets_a_profiles_day(tmp_path):
    rt = _runtime(tmp_path)
    for m, symbol in ((30, "AAA"), (35, "BBB")):
        assert rt._judged(plan(13, m, symbol=symbol))["profile"]["takes"]
    rt.set_profile("tested", 1000.0)
    rt.set_profile("careful", 1000.0)
    third = rt._judged(plan(13, 40, symbol="CCC"))["profile"]
    assert not third["takes"] and "2 trades for today are taken" in third["reason"]


def test_a_profile_switched_away_from_still_follows_its_open_trade(tmp_path):
    rt = _runtime(tmp_path)
    a = plan(13, 30, symbol="AAA")
    assert rt._judged(a)["profile"]["takes"]
    rt.set_profile("bold", 1000.0)
    rt.process(bar(int(a["ts"]) + 60, 100.0, 100.1, 98.5, 98.6, tf=1, symbol="AAA"))  # through Careful's stop
    saved = rt.journal.rows("profile_outcome")
    assert len(saved) == 1 and saved[0]["profile"] == "careful" and saved[0]["outcome"] == "loss"
    rt.set_profile("careful", 1000.0)
    assert rt.desk.status()["closed_r"] == pytest.approx(-1.05) and rt.desk.status()["open"] == 0


def test_a_profile_first_used_mid_session_takes_up_its_day_from_the_journal(tmp_path, monkeypatch):
    journal, earlier = Journal(tmp_path), ProfileDesk("careful", "futures")
    for alert in (plan(13, 30, symbol="AAA"), plan(13, 35, symbol="BBB")):  # an earlier run today, on Careful
        journal.write("alert", alert["ts"], earlier.judge(alert))
    rt = _runtime(tmp_path, "tested")
    monkeypatch.setattr(rt, "exchange_now", lambda: float(ts(0, 13, 45)))
    rt._day_restored = True  # as once the warm-up has read the journal back
    rt.set_profile("careful", 1000.0)
    assert rt.desk.status()["trades_today"] == 2
    assert not rt._judged(plan(13, 50, symbol="CCC"))["profile"]["takes"]


def test_the_crowding_count_carries_over_a_switch(tmp_path):
    rt = _runtime(tmp_path, "tested")
    rt._judged(plan(13, 30, symbol="AAA"))
    rt.set_profile("bold", 1000.0)
    assert rt.desk.crowd(ts(0, 13, 35)) == 1  # the market's grade-A plans, whichever profile saw them


# ----- the buzz ------------------------------------------------------------------------------------------------
def test_router_holds_back_what_the_profile_skips_and_says_why():
    careful, tested = ProfileDesk("careful", "futures"), ProfileDesk("tested", "futures")
    high = plan(13, 30, tier="high")
    decision = Router(NotifyPrefs(level="high")).decide(careful.judge(high))
    assert not decision.send and decision.reason.startswith("Careful skips it:")
    assert Router(NotifyPrefs(level="high")).decide(tested.judge(high)).send


def test_level_reasons_come_before_the_profile():
    careful = ProfileDesk("careful", "futures")
    decision = Router(NotifyPrefs(level="critical")).decide(careful.judge(plan(13, 30, tier="high")))
    assert "below your level" in decision.reason


# ----- settings, descriptions --------------------------------------------------------------------------------
def test_profile_setting_round_trips_and_rejects_unknown_names():
    assert from_dict({"notify": {"profile": "bold"}}).notify.profile == "bold"
    assert NotifySettings().profile == "tested"
    with pytest.raises(ValueError, match="profile must be one of"):
        NotifySettings(profile="yolo")


def test_descriptions_quote_the_measured_record_and_rupees_at_your_risk():
    rows = {r["key"]: r for r in describe("futures", 1000.0)}
    assert set(rows) == set(PROFILE_KEYS)
    assert rows["careful"]["rupees"] == {"worst_day": -2200, "worst_run": -12900, "day_limit": -2000}
    assert rows["tested"]["rupees"]["day_limit"] is None
    assert "+0.10R ± 0.09" in rows["careful"]["record"] and "Not told apart from zero" in rows["careful"]["record"]
    assert "no price history" in record_text("bold", "options")


def test_every_record_says_how_many_of_its_trades_lost_money_after_costs():
    # A careful profile is careful about the size of its bad day, not about how often it loses: the record says both.
    assert "58% of its trades lost money after costs, 33% the whole stop" in record_text("careful", "futures")
    assert "54% of its trades lost money after costs" in record_text("tested", "futures")
    assert "59% of its trades lost money after costs" in record_text("careful", "cash")
    assert "58% of its trades lost money after costs" in record_text("careful", "options")  # futures shown


# ----- the checklist -------------------------------------------------------------------------------------------
def test_checklist_covers_every_factor_in_three_groups():
    rows = expand(checklist(plan(13, 30), {"crowd": 2, "heavy": True, "vix_pct": 0.8, "rvol": 1.7}, "futures"))
    assert [r["key"] for r in rows] == [f.key for f in INVENTORY]
    groups = {r["group"] for r in rows}
    assert groups == {"decides", "context", "not measured"}
    by = {r["key"]: r for r in rows}
    assert by["core"]["value"] == "2 of 3" and by["core"]["has"] is True
    assert by["costs"]["has"] is True and "futures costs" in by["costs"]["value"]
    assert by["crowded"]["has"] is True and by["heavyweight"]["has"] is True
    assert by["high_vix"]["has"] is True and by["high_rvol"]["value"] == "1.7x"
    assert by["ban"]["group"] == "not measured" and by["ban"]["value"] is None
    assert "z" in by["crowded"]["note"]  # every context factor quotes its test


def test_checklist_text_names_what_is_not_measured():
    text = checklist_text(checklist(plan(13, 30), {}, "futures"))
    assert "✓ Zone untested" in text and "Not measured, check yourself:" in text and "F&O ban list" in text


def test_every_context_factor_quotes_a_test_or_a_reason():
    assert all(f.note for f in INVENTORY)
    assert {k for k, f in FACTORS.items() if f.group == "context" and "z " in f.note} >= {"crowded", "nifty15_with"}


def test_context_book_measures_the_day_from_the_plan_side():
    book = ContextBook()
    for d in range(6):  # six past sessions: open 100, range 2 (1 on the last one), 1,000 shares a minute
        for m in range(375):
            hi = 101.0 if d < 5 else 100.5
            book.on_bar(bar(ts(d, 9, 15) + 60 * m, 100.0, hi, 99.0, 100.0, v=1000.0, tf=1, symbol="SBIN"))
    today = ts(6, 9, 15)
    book.on_bar(bar(today, 101.0, 101.0, 101.0, 101.0, v=3000.0, tf=1, symbol="SBIN"))  # gaps up 1%, 3x volume
    book.on_bar(bar(today + 60, 101.0, 102.0, 100.0, 100.5, v=3000.0, tf=1, symbol="SBIN"))
    long = book.facts("SBIN", today + 60, bull=True)
    assert long["gap_bp"] == pytest.approx(100.0) and long["move_bp"] == pytest.approx(-49.5, abs=0.1)
    assert long["location"] == pytest.approx(0.25) and long["rvol"] == pytest.approx(3.0)
    assert long["prior_range_x"] == pytest.approx(0.75)  # yesterday's range 1.5 against a usual 2
    short = book.facts("SBIN", today + 60, bull=False)
    assert short["gap_bp"] == pytest.approx(-100.0) and short["location"] == pytest.approx(0.75)
    assert long["nifty_range_pct"] is None  # NIFTY not watched: not known, never guessed


# ----- the guards ----------------------------------------------------------------------------------------------
def _replay(profile: str, bars: list, symbols: list[str]) -> tuple[list[dict], list[dict]]:
    from obscan.config import ScannerConfig
    from obscan.runtime import IdleFeed, Runtime

    seen: list[dict] = []
    rt = Runtime(IdleFeed(symbols), ScannerConfig(), 0, sinks=[seen.append],
                 routers={"phone": Router(NotifyPrefs(level="high"))})
    rt.set_instrument("futures", 500_000.0)
    rt.set_profile(profile, 1000.0)
    for b in bars:
        rt.process(b)
    return seen, rt.tracker.results


@pytest.fixture(scope="module")
def replays():
    from obscan.feeds.simulator import SimulatedFeed
    from obscan.live import index_extras

    symbols = ["NIFTY", "HDFCBANK", "RELIANCE", "SBIN", "INFY", "TCS", "ICICIBANK", "AXISBANK"]
    bars = SimulatedFeed(symbols=symbols, extras=index_extras(symbols), seed=5, warmup_days=0).bars(4)
    return {p: _replay(p, bars, symbols) for p in PROFILE_KEYS}


def _content(alert: dict) -> dict:
    return {k: v for k, v in alert.items() if k not in ("profile", "route")}


def test_no_profile_changes_an_alert_or_the_forward_test(replays):
    base_alerts, base_outcomes = replays["tested"]
    plans = [a for a in base_alerts if a.get("grade") == "A" and a.get("plan")]
    assert len(base_alerts) > 50 and plans, "the replay must contain grade-A plans"
    for profile in ("careful", "bold"):
        alerts, outcomes = replays[profile]
        assert [_content(a) for a in alerts] == [_content(a) for a in base_alerts]
        assert outcomes == base_outcomes  # every grade-A plan is still scored at 2R, whatever the profile
        assert json.dumps([_content(a) for a in alerts], sort_keys=True, default=str)


def test_careful_buzzes_only_critical_plans_and_never_more_than_tested(replays):
    def sent(profile: str) -> set[tuple[str, int]]:
        return {(a["symbol"], a["ts"]) for a in replays[profile][0]
                if a.get("plan") and a.get("grade") == "A" and a["route"]["phone"]["send"]}

    careful = [a for a in replays["careful"][0] if a.get("plan") and a["route"]["phone"]["send"]]
    assert all(a["tier"] == "critical" and a["profile"]["takes"] for a in careful)
    assert sent("careful") <= sent("tested")
    assert all(a["profile"]["key"] == "tested" for a in replays["tested"][0] if a.get("plan"))


def test_grade_a_plans_carry_the_checklist(replays):
    plans = [a for a in replays["tested"][0] if a.get("grade") == "A" and a.get("plan")]
    assert all(len(a["checklist"]) >= 20 for a in plans)
    assert all("checklist" not in a for a in replays["tested"][0] if a.get("grade") != "A")
