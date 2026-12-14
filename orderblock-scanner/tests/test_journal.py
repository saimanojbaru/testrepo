import os
import stat

import pytest

from obscan.journal import Journal, PlanTracker, changed_keys, day_name, record, record_text
from tests.helpers import bar, ts


def plan(direction="bull", entry=100.0, stop=99.0, target=102.0, at=None, grade="A", symbol="TEST"):
    return {"ts": at or ts(0, 10, 1), "symbol": symbol, "direction": direction, "entry": entry, "stop": stop,
            "target": target, "grade": grade, "tier": "critical"}


def minute(h, m, o, hi, lo, c, symbol="TEST", day=0):
    return bar(ts(day, h, m), o, hi, lo, c, symbol=symbol)


def test_journal_writes_private_daily_files_and_reads_back(tmp_path):
    j = Journal(tmp_path / "journal")
    j.write("alert", ts(0, 10, 0), symbol="SBIN", plan="x")
    j.write("outcome", ts(0, 11, 0), r=1.5)
    j.write("alert", ts(1, 10, 0), symbol="INFY")
    days = j.days()
    assert days == [day_name(ts(0, 10, 0)), day_name(ts(1, 10, 0))]
    path = tmp_path / "journal" / f"{days[0]}.jsonl"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    rows = j.read(days[0])
    assert [r["kind"] for r in rows] == ["alert", "outcome"] and rows[0]["symbol"] == "SBIN"
    with path.open("a") as fh:
        fh.write('{"kind": "alert", "cut sh')  # a line cut short by a crash is skipped
    assert len(j.read(days[0])) == 2
    assert [r["symbol"] for r in j.rows("alert")] == ["SBIN", "INFY"]
    assert j.read("../../etc/passwd") == [] and j.read("2099-01-01") == []
    assert Journal(tmp_path / "none").days() == []


def test_journal_prunes_old_days(tmp_path):
    j = Journal(tmp_path, keep_days=30)
    old = tmp_path / "2000-01-01.jsonl"
    old.write_text("{}\n")
    j.write("session", ts(0, 9, 15))
    assert not old.exists() and len(j.days()) == 1


def test_journal_survives_an_unwritable_folder(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    Journal(blocker / "journal").write("alert", ts(0, 10, 0))  # logs, does not raise


def test_changed_keys_names_only():
    assert changed_keys({"feed": "kite", "telegram": {"bot_token": "SECRET", "enabled": True}}) == [
        "feed", "telegram.bot_token", "telegram.enabled"]


def test_tracker_win_loss_and_skips_the_alert_bar(tmp_path):
    j = Journal(tmp_path)
    t = PlanTracker(j)
    t.watch(plan())
    t.watch(plan(direction="bear", entry=100, stop=101, target=98, symbol="OTHER"))
    # A bar that started before the alert (the touching bar itself) does not count.
    assert t.on_bar(minute(10, 0, 100, 103, 98, 100)) == []
    assert t.on_bar(minute(10, 1, 100, 101, 99.5, 100.5)) == []
    done = t.on_bar(minute(10, 2, 100.5, 102.1, 100.2, 102))
    assert done[0]["outcome"] == "win" and done[0]["r"] == pytest.approx(2.0)
    lost = t.on_bar(minute(10, 1, 100, 101.2, 98.5, 99, symbol="OTHER"))  # stop and target both: loss
    assert lost[0]["outcome"] == "loss" and lost[0]["r"] == -1.0
    assert t.pending() == 0 and len(t.results) == 2
    assert [r["outcome"] for r in j.rows("outcome")] == ["win", "loss"]


def test_tracker_timeout_target_default_and_bad_plans():
    t = PlanTracker()
    t.watch(plan(target=None))
    t.watch({"ts": ts(0, 10, 1), "symbol": "TEST", "direction": "bull"})  # no plan numbers
    t.watch(plan(stop=101))  # stop on the wrong side
    assert t.pending() == 1 and t.open["TEST"][0].target == pytest.approx(102.0)
    for i in range(119):
        assert t.on_bar(minute(10 + (1 + i) // 60, (1 + i) % 60, 100, 100.5, 99.5, 100.5)) == []
    done = t.on_bar(minute(12, 0, 100, 100.5, 99.5, 100.5))
    assert done[0]["outcome"] == "timeout" and done[0]["r"] == pytest.approx(0.5)
    assert t.on_bar(minute(12, 1, 100, 101, 99, 100, symbol="NONE")) == []
    assert t.on_bar(bar(ts(0, 12, 0), 1, 1, 1, 1, tf=5)) == []


def test_tracker_always_exits_at_the_tested_2r():
    # The forward test measures the plan the backtest measured: a card showing a farther (or nearer)
    # structural level still exits at 2R.
    t = PlanTracker()
    t.watch(plan(target=105.0))
    t.watch(plan(direction="bear", entry=100, stop=101, target=99.5, symbol="OTHER"))
    assert t.open["TEST"][0].target == pytest.approx(102.0)
    assert t.open["OTHER"][0].target == pytest.approx(98.0)


def test_tracker_closes_before_the_session_end_and_on_a_new_day():
    t = PlanTracker()
    t.watch(plan(at=ts(0, 15, 20)))
    assert t.on_bar(minute(15, 20, 100, 100.4, 99.8, 100.2)) == []
    done = t.on_bar(minute(15, 24, 100, 100.4, 99.8, 100.3))
    assert done[0]["outcome"] == "timeout" and done[0]["r"] == pytest.approx(0.3)
    t.watch(plan(at=ts(0, 15, 0)))
    done = t.on_bar(minute(9, 15, 100, 100.4, 99.8, 100.3, day=1))
    assert done[0]["outcome"] == "timeout" and done[0]["r"] is None


def test_a_plan_whose_last_bar_never_comes_is_closed_by_the_clock():
    t = PlanTracker()
    t.watch(plan(at=ts(0, 15, 0)))                       # deadline 15:25
    t.watch(plan(at=ts(0, 15, 10), symbol="OTHER"))      # deadline 15:25 too
    t.watch(plan(at=ts(0, 14, 0), symbol="LATE"))         # deadline 15:25 (two hours would be 16:00)
    assert t.on_bar(minute(15, 10, 100, 100.4, 99.8, 100.2)) == []
    assert t.expire(ts(0, 15, 24), lambda s: 100.4) == []  # not due yet
    done = t.on_bar(minute(15, 24, 100, 100.4, 99.8, 100.3, symbol="OTHER"))  # OTHER's own last bar came
    assert [d["symbol"] for d in done] == ["OTHER"] and done[0]["exit_ts"] == ts(0, 15, 25)
    prices = {"TEST": 100.5, "LATE": None}
    done = t.expire(ts(0, 15, 26), prices.get)           # TEST and LATE sent nothing after 15:10: flat by the clock
    by = {d["symbol"]: d for d in done}
    assert set(by) == {"TEST", "LATE"} and all(d["exit_ts"] == ts(0, 15, 25) for d in done)
    assert by["TEST"]["outcome"] == "timeout" and by["TEST"]["r"] == pytest.approx(0.5)
    assert by["TEST"]["exit_price"] == 100.5 and by["LATE"]["r"] is None  # no price: no result, still closed
    assert t.pending() == 0 and len(t.results) == 3
    assert t.expire(ts(0, 15, 30), prices.get) == []    # nothing closes twice


def test_record_by_grade_with_costs():
    rows = [{"alert_ts": ts(d, 10, 0), "grade": g, "r": r, "outcome": "win" if (r or 0) > 0 else "loss",
             "entry": 100.0, "stop": 99.0} for d, g, r in [(0, "A", 2.0), (0, "A", -1.0), (1, "A", 2.0),
                                                           (1, "C", -1.0), (2, "B", None)]]
    rec = record(rows)
    assert rec["A"] == {"n": 3, "days": 2, "win": pytest.approx(2 / 3), "avg_r": 1.0, "se": rec["A"]["se"]}
    assert rec["all"]["n"] == 4 and "B" not in rec
    assert record(rows, cost_bps=10)["A"]["avg_r"] == pytest.approx(0.9)
    text = record_text(rec)
    assert "Grade A: n=3 over 2 day(s), win 67%, avg +1.00R" in text and "Too few trades" in text
    assert record_text({}).startswith("No plan alert has finished yet")


def test_record_command(tmp_path, capsys):
    from obscan.__main__ import main

    j = Journal(tmp_path)
    for d, r in enumerate([2.0, -1.0]):
        j.write("outcome", ts(d, 11, 0), {"alert_ts": ts(d, 10, 0), "grade": "A", "r": r,
                                          "outcome": "win" if r > 0 else "loss", "entry": 100.0, "stop": 99.0})
    main(["record", "--journal", str(tmp_path), "--cost-bps", "5"])
    out = capsys.readouterr().out
    assert "2 finished plan alert(s)" in out and "Costs: 5.0 bps" in out and "avg +0.45R" in out


def test_record_command_leaves_practice_out_and_shows_options_and_the_forward_test(tmp_path, capsys, monkeypatch):
    from obscan.__main__ import main

    monkeypatch.setenv("OBSCAN_HOME", str(tmp_path / "home"))  # default settings: options at Rs 5L
    j = Journal(tmp_path / "journal")
    for d, r in enumerate([2.0, -1.0]):
        j.write("outcome", ts(d, 11, 0), {"alert_ts": ts(d, 10, 0), "grade": "A", "r": r,
                                          "outcome": "win" if r > 0 else "loss", "entry": 100.0, "stop": 99.0})
    j.write("outcome", ts(2, 11, 0), {"alert_ts": ts(2, 10, 0), "grade": "A", "r": 2.0, "outcome": "win",
                                      "entry": 100.0, "stop": 99.0, "practice": True})
    j.write("option_outcome", ts(2, 11, 0), {"alert_ts": ts(2, 10, 0), "grade": "A", "r": 1.5, "practice": True})
    main(["record", "--journal", str(tmp_path / "journal")])
    out = capsys.readouterr().out
    assert "1 practice result(s) (simulated prices) left out" in out and "avg +0.50R" in out
    assert "Option results: none yet (1 practice result(s) left out)" in out
    assert "Instrument in settings: options" in out and "Forward test (registered 2026-12-13)" in out


def test_rows_carry_schema_and_app_version(tmp_path):
    from obscan import __version__
    from obscan.journal import SCHEMA_VERSION

    j = Journal(tmp_path)
    j.write("alert", ts(0, 10, 0), symbol="SBIN")
    row = j.rows("alert")[0]
    assert row["v"] == SCHEMA_VERSION and row["app"] == __version__


def test_outcome_rows_keep_what_an_audit_needs():
    t = PlanTracker()
    t.watch({**plan(), "zone_id": "z1", "checks": {"time": True, "vwap": False}})
    out = t.on_bar(minute(10, 2, 100.0, 102.5, 99.8, 102.2))
    assert out[0]["zone_id"] == "z1" and out[0]["checks"] == {"time": True, "vwap": False}
    assert out[0]["exit_price"] == 102.0 and out[0]["outcome"] == "win"


def test_option_result_is_net_of_spread_and_charges_over_the_cards_risk():
    from obscan.costs import charges
    from obscan.journal import option_record, option_result

    alert = {**plan(), "option": {"key": "K", "label": "TEST 100 CE", "lot": 500, "risk_lot": 1000, "practice": False,
                                  "iv": 18.5}}
    outcome = {"exit_ts": ts(0, 10, 30), "r": 2.0, "outcome": "win"}
    row = option_result(alert, {"ask": 10.0, "spread": 0.2}, 12.0, 0.2, outcome)
    pnl = (12.0 - 10.0) * 500 - charges("options", 5000, 6000)
    assert row["r"] == pytest.approx(pnl / 1000, abs=0.001) and row["stock_r"] == 2.0 and not row["practice"]
    assert row["iv"] == 18.5  # the forward test reports results by the implied volatility at the alert
    missing = option_result(alert, {}, 12.0, 0.2, outcome)
    assert missing["r"] is None and "no quote" in missing["error"]
    rows = [row, {**row, "alert_ts": ts(1, 10, 1), "r": -1.0}, missing]
    rec = option_record(rows)
    assert rec["A"]["n"] == 2 and rec["A"]["days"] == 2 and rec["all"]["win"] == 0.5


# ----- the furthest move each way, for the Research tab (never part of the result) ----------------------------
def test_tracker_keeps_the_best_and_worst_move_of_a_win():
    t = PlanTracker()
    t.watch(plan())                                         # entry 100, stop 99 (1R = 1.0), target 102, at 10:01
    assert t.on_bar(minute(10, 1, 100, 101.4, 99.6, 101.0)) == []
    done = t.on_bar(minute(10, 2, 101, 102.1, 99.7, 102.0))
    row = done[0]
    assert row["outcome"] == "win" and row["r"] == pytest.approx(2.0)
    assert row["mfe_r"] == pytest.approx(2.0) and row["mae_r"] == pytest.approx(-0.4)
    assert row["mfe_ts"] == ts(0, 10, 3) and row["held_min"] == 2


def test_a_stop_bars_best_is_not_counted_because_its_order_is_unknown():
    t = PlanTracker()
    t.watch(plan())
    t.on_bar(minute(10, 1, 100, 101.5, 99.5, 100.4))        # best +1.5R at 10:02
    done = t.on_bar(minute(10, 2, 100.4, 102.5, 98.9, 99.0))  # stop and target in one bar: a loss, as always
    row = done[0]
    assert row["outcome"] == "loss" and row["r"] == -1.0
    assert row["mfe_r"] == pytest.approx(1.5) and row["mfe_ts"] == ts(0, 10, 2) and row["mae_r"] == -1.0


def test_a_short_plan_that_faded_keeps_its_best_move_when_the_clock_closes_it():
    t = PlanTracker()
    t.watch(plan(direction="bear", entry=100, stop=101, target=98, at=ts(0, 15, 0)))
    t.on_bar(minute(15, 0, 100, 100.2, 99.2, 99.4))          # best +0.8R (the low), worst -0.2R
    done = t.expire(ts(0, 15, 26), lambda _s: 99.9)
    row = done[0]
    assert row["outcome"] == "timeout" and row["r"] == pytest.approx(0.1)
    assert row["mfe_r"] == pytest.approx(0.8) and row["mae_r"] == pytest.approx(-0.2)
    assert row["held_min"] == 25 and t.open_keys() == set()
    t.watch(plan(at=ts(0, 14, 0)))
    assert t.open_keys() == {("TEST", ts(0, 14, 0))}
