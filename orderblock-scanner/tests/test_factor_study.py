"""scripts/factor_study.py on one made-up session: every factor lands where it should."""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from obscan.timeutil import ist_day
from tests.helpers import ts

ROOT = Path(__file__).resolve().parent.parent
IST = timezone(timedelta(hours=5, minutes=30))


def load_script():
    spec = importlib.util.spec_from_file_location("factor_study_script", ROOT / "scripts" / "factor_study.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


study = load_script()


def write_session(path: Path, price_at) -> None:
    """One bar a minute from 09:15 to 15:29 IST, 0.05 either side of the price."""
    lines = ["timestamp,open,high,low,close,volume,oi"]
    for m in range(9 * 60 + 15, 15 * 60 + 30):
        p = price_at(m)
        stamp = datetime.fromtimestamp(ts(0, m // 60, m % 60), IST).isoformat()
        lines.append(f"{stamp},{p},{p + 0.05},{p - 0.05},{p},100,")
    path.write_text("\n".join(lines) + "\n")


def touch(hh: int, mm: int, grade: str, direction: str, entry: float, stop: float, r: float) -> dict:
    target = entry + 2 * (entry - stop)
    return {"day": ist_day(ts(0, hh, mm)), "grade": grade, "symbol": "TEST", "direction": direction, "r": r,
            "entry_ts": ts(0, hh, mm), "entry": entry, "stop": stop, "target": target,
            "risk_bps": abs(entry - stop) / entry * 1e4}


@pytest.fixture
def result(tmp_path: Path) -> dict:
    # The stock sits at 100 until 13:00, then rises 0.02 a minute: the 13:00 bull plan (stop 99.8, target 100.4)
    # wins at 2R on time and at 1.9R entered a minute late (at 100.02). NIFTY rises a point a minute all day.
    write_session(tmp_path / "TEST.csv", lambda m: 100.0 if m <= 13 * 60 else round(100 + 0.02 * (m - 13 * 60), 2))
    write_session(tmp_path / "nifty.csv", lambda m: 25000.0 + (m - (9 * 60 + 15)))
    touches = [touch(13, 0, "A", "bull", 100.0, 99.8, 2.0),
               touch(15, 25, "A", "bear", 100.0, 100.3, 0.0),   # its alert comes at 15:26, after the square-off
               touch(10, 0, "C", "bull", 100.0, 99.7, -1.0)]
    (tmp_path / "ho_live_fixed.json").write_text(json.dumps(touches))
    return study.main(["--exports", str(tmp_path), "--bars", f"ho={tmp_path}", "--nifty",
                       f"ho={tmp_path / 'nifty.csv'}", "--out", str(tmp_path / "out.json")])


def test_a_late_entry_is_priced_at_the_later_close_in_the_plans_own_r(result):
    level = result["pooled"]["late_entry_a"]["level"]
    assert level[0]["mean"] == pytest.approx(1.0)   # 2R on time; the 15:26 alert cannot be traded (0R)
    assert level[1]["mean"] == pytest.approx(0.95)  # (100.4 - 100.02) / 0.2 = 1.9R, and 0R
    assert result["pooled"]["late_entry_a"]["change"][1]["mean"] == pytest.approx(-0.05)


def test_alerts_after_the_square_off_are_counted_and_tiered_low(result):
    assert result["pooled"]["square_off_alerts"] == [1, 2]
    tiers = result["pooled"]["tiers"]["futures"]["by_tier"]
    # the 13:00 plan's 20 bp stop leaves less than nothing after futures costs: it no longer reaches the phone
    assert tiers["low"]["n"] == 1 and tiers["medium"]["n"] == 1 and "high" not in tiers and "critical" not in tiers
    assert result["pooled"]["tiers"]["futures"]["loud"]["n"] == 0


def test_nifty_is_signed_in_the_plans_direction(result):
    a = result["samples"]["ho"]["grade_a"]
    assert a["nifty_bp"]["with >25bp"]["gross"]["n"] == 1      # the bull plan, NIFTY up 225 points by 13:00
    assert a["nifty_bp"]["against >25bp"]["gross"]["n"] == 1   # the bear plan
    assert a["nifty15_bp"]["with >5bp"]["gross"]["n"] == 1     # 15 points in 15 minutes, about 6 bp
    assert a["stop_atr"]["2-3"]["gross"]["n"] == 1             # a 0.2 stop over a 0.1 one-minute range
    assert result["samples"]["ho"]["all_grades"]["all"]["gross"]["n"] == 3
