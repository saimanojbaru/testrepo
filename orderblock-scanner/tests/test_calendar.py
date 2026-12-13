"""The day's calendar: computed expiries, the events the user enters, and who each concerns."""

from datetime import date

import pytest

from obscan.calendar import (
    MAX_EVENTS,
    calendar_text,
    event_text,
    expiries_on,
    expiring,
    for_symbol,
    parse_events,
    today,
)
from obscan.config import ScannerConfig
from obscan.runtime import IdleFeed, Runtime
from obscan.settings import Settings, apply_update, from_dict, public_view
from obscan.timeutil import day_start_utc

TUE_15_DEC = (date(2026, 12, 15) - date(1970, 1, 1)).days


def day_of(text):
    return (date.fromisoformat(text) - date(1970, 1, 1)).days


def at(day, hh=10, mm=0):
    return day_start_utc(day) + hh * 3600 + mm * 60


def test_events_parse_into_date_order_with_optional_times():
    events = parse_events("2026-12-18 TCS results\n\n  2026-12-05 10:00 RBI policy  \n2026-12-05 Budget")
    assert [e.label for e in events] == ["Budget", "RBI policy", "TCS results"]
    assert events[1].minute == 10 * 60 and events[0].minute is None
    assert event_text(events) == ["2026-12-05 Budget", "2026-12-05 10:00 RBI policy", "2026-12-18 TCS results"]
    assert parse_events(["2026-12-05 9:15 Open"])[0].as_dict() == {"date": "2026-12-05", "time": "09:15",
                                                                    "label": "Open"}
    assert parse_events("") == () and parse_events(None) == ()
    assert len(parse_events(f"2026-12-05 {'x' * 200}")[0].label) == 80


@pytest.mark.parametrize("line, problem", [("tomorrow RBI", "should look like"), ("2026-12-05", "should look like"),
                                           ("2026-02-30 Results", "invalid date"),
                                           ("2026-12-05 25:00 RBI", "invalid time"),
                                           ("2026-12-05 10:75 RBI", "invalid time")])
def test_bad_events_say_what_is_wrong(line, problem):
    with pytest.raises(ValueError, match=problem):
        parse_events([line])


def test_event_count_is_capped():
    with pytest.raises(ValueError, match=f"at most {MAX_EVENTS}"):
        parse_events([f"2026-12-05 event {i}" for i in range(MAX_EVENTS + 1)])


@pytest.mark.parametrize("day, expected", [
    ("2026-12-15", ["NIFTY"]),                                                   # NSE weekly, Tuesday
    ("2026-12-29", ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "stock options"]),  # last Tuesday
    ("2026-12-17", ["SENSEX"]),                                                  # BSE weekly, Thursday
    ("2026-12-31", ["SENSEX", "BANKEX"]),                                        # last Thursday
    ("2026-12-16", []),
])
def test_expiries_follow_the_exchange_schedules(day, expected):
    assert expiries_on(day_of(day)) == expected


def test_today_lists_the_days_events_and_the_week_ahead():
    events = parse_events(["2026-12-15 10:00 RBI policy", "2026-12-18 TCS results", "2026-12-30 Far away",
                           "2026-12-14 Yesterday"])
    info = today(at(TUE_15_DEC), events)
    assert info["date"] == "2026-12-15" and info["expiries"] == ["NIFTY"]
    assert [e["label"] for e in info["events"]] == ["RBI policy"]
    assert [e["label"] for e in info["upcoming"]] == ["TCS results"]
    text = calendar_text(info)
    assert "Expiring today: NIFTY" in text and "Event: 10:00 RBI policy" in text and "2026-12-18 TCS results" in text


def test_calendar_text_without_events_points_to_settings():
    text = calendar_text(today(at(day_of("2026-12-16"))))
    assert "Expiring today: nothing" in text and "add them in Settings" in text


def test_an_event_concerns_the_symbol_it_names_or_everyone_if_it_names_none():
    events = today(at(TUE_15_DEC), parse_events(["2026-12-15 TCS results", "2026-12-15 10:00 RBI policy",
                                                  "2026-12-15 TCSL thing"]))["events"]
    watched = ["TCS", "INFY", "BAJAJ-AUTO"]
    assert for_symbol(events, "TCS", watched) == ["TCS results", "TCSL thing", "10:00 RBI policy"]
    assert for_symbol(events, "INFY", watched) == ["TCSL thing", "10:00 RBI policy"]  # TCSL is no watched name
    named = today(at(TUE_15_DEC), parse_events(["2026-12-15 BAJAJ-AUTO sales"]))["events"]
    assert for_symbol(named, "BAJAJ-AUTO", watched) == ["BAJAJ-AUTO sales"] and for_symbol(named, "TCS", watched) == []


def test_expiring_reads_index_schedules_and_the_stock_monthly():
    month_end = expiries_on(day_of("2026-12-29"))
    assert expiring("BANKNIFTY", month_end, True) and expiring("SBIN", month_end, False)
    weekly = expiries_on(TUE_15_DEC)
    assert expiring("NIFTY", weekly, True) and not expiring("SBIN", weekly, False)
    assert not expiring("SENSEX", weekly, True)


def test_settings_keep_events_as_tidy_text():
    s = from_dict({"events": "2026-12-18 TCS results\n2026-12-05 10:00 RBI policy\n"})
    assert s.events == ("2026-12-05 10:00 RBI policy", "2026-12-18 TCS results")
    s2 = apply_update(s, {"events": ["2027-01-05 Expiry check"]})
    assert s2.events == ("2027-01-05 Expiry check",) and public_view(s2, 0)["events"] == ["2027-01-05 Expiry check"]
    with pytest.raises(ValueError):
        apply_update(s, {"events": "next week RBI"})
    with pytest.raises(ValueError):
        Settings(events=("bad",))


def test_pulse_and_plan_alerts_carry_the_days_calendar():
    rt = Runtime(IdleFeed(["TCS", "INFY", "NIFTY"]), ScannerConfig(), 0)
    rt.events = parse_events(["2026-12-29 TCS results", "2026-12-29 11:00 RBI policy"])
    rt.exchange_now = lambda: float(at(day_of("2026-12-29")))
    pulse = rt.pulse_message()
    assert pulse["calendar"]["expiries"][-1] == "stock options" and len(pulse["calendar"]["events"]) == 2
    tiles = {t["symbol"]: t for t in (*pulse["tiles"], *pulse["indices"])}
    assert tiles["TCS"]["events"] == ["TCS results", "11:00 RBI policy"] and tiles["TCS"]["expiry_today"]
    assert tiles["INFY"]["events"] == ["11:00 RBI policy"] and tiles["NIFTY"]["expiry_today"]


def test_splits_bonuses_and_demergers_in_the_calendar_are_corporate_actions():
    from obscan.calendar import corporate_actions

    events = parse_events(["2026-12-15 ITC bonus 1:10", "2026-12-16 SBIN results", "2026-12-17 TMPV demerger",
                           "2026-12-18 stock split day", "2026-12-21 INFY split 1:2"])
    day = (date(2026, 12, 15) - date(1970, 1, 1)).days
    assert corporate_actions(events, ["ITC", "SBIN", "TMPV"]) == {"ITC": day, "TMPV": day + 2}
