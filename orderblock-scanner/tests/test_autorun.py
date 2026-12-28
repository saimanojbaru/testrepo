"""Auto-run (0.22.0): the Android app starts the scanner at 08:30 on trading days and reminds the user to log in.

The schedule lives in the Kotlin shell (``Schedule.kt``, unit-tested there); these tests keep its calendar equal to
the engine's, pin the manifest entries it needs, and cover the login check the reminder reads. Nothing here reaches
a rule, a fingerprint or an alert.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from obscan import mobile
from obscan.calendar import FIXED_HOLIDAYS
from obscan.mobile import broker_to_log_in
from obscan.settings import BrokerAuth, Settings

APP = Path(__file__).resolve().parents[1] / "android" / "app" / "src" / "main"
SCHEDULE = APP / "java" / "com" / "obscan" / "app" / "Schedule.kt"
MANIFEST = APP / "AndroidManifest.xml"
IST_0830_29_DEC = datetime(2026, 12, 29, 3, 0, tzinfo=UTC).timestamp()  # Tuesday, 08:30 in India
IST_0200_29_DEC = datetime(2026, 12, 28, 20, 30, tzinfo=UTC).timestamp()  # before Upstox's 03:30 reset


def test_the_apps_auto_run_knows_the_engines_fixed_date_holidays():
    source = SCHEDULE.read_text(encoding="utf-8")
    listed = re.search(r"val FIXED_HOLIDAYS = setOf\(([^)]*)\)", source)
    assert listed is not None
    kotlin = {(int(n) // 100, int(n) % 100) for n in re.findall(r"\d+", listed.group(1))}
    assert kotlin == FIXED_HOLIDAYS


def test_the_apps_auto_run_starts_at_0830_and_its_stop_comes_after_the_close():
    source = SCHEDULE.read_text(encoding="utf-8")
    assert "START_MIN = 8 * 60 + 30" in source
    assert "ORDERS_SHUT_MIN = 9 * 60 + 7" in source  # the Signals rules' cut-off: a login later misses the pre-open
    assert "CLOSE_MIN = 15 * 60 + 45" in source  # after the 15:29 prices and the 15:30 close


def test_the_manifest_lets_auto_run_start_the_scanner_and_keeps_its_receiver_private():
    manifest = MANIFEST.read_text(encoding="utf-8")
    for permission in ("RECEIVE_BOOT_COMPLETED", "USE_EXACT_ALARM"):
        assert f'android:name="android.permission.{permission}"' in manifest
    assert re.search(r'SCHEDULE_EXACT_ALARM"\s+android:maxSdkVersion="32"', manifest)
    receiver = re.search(r'<receiver\s+android:name="\.AutoRunReceiver"\s+android:exported="false">(.*?)</receiver>',
                         manifest, re.S)
    assert receiver is not None
    assert "BOOT_COMPLETED" in receiver.group(1) and "MY_PACKAGE_REPLACED" in receiver.group(1)


def test_a_login_is_needed_only_for_a_broker_feed_with_a_token_from_before_the_nightly_reset():
    fresh = BrokerAuth(api_key="k", access_token="t", token_time=int(IST_0830_29_DEC) - 600)
    stale = BrokerAuth(api_key="k", access_token="t", token_time=int(IST_0200_29_DEC))
    assert broker_to_log_in(Settings(), IST_0830_29_DEC) == ""  # the simulator needs none
    assert broker_to_log_in(Settings(feed="upstox", upstox=stale), IST_0830_29_DEC) == "upstox"
    assert broker_to_log_in(Settings(feed="upstox", upstox=fresh), IST_0830_29_DEC) == ""
    assert broker_to_log_in(Settings(feed="kite"), IST_0830_29_DEC) == "kite"  # never logged in


def test_the_login_check_answers_nothing_while_the_engine_is_off():
    assert mobile.login_needed() == ""


def test_a_failing_login_check_never_reaches_the_app(monkeypatch):
    class Broken:
        def login_needed(self, now):
            raise RuntimeError("settings unreadable")

    monkeypatch.setattr(mobile, "_host", Broken())
    assert mobile.login_needed() == ""
