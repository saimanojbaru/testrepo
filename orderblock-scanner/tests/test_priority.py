import pytest

from obscan.priority import Classifier, NotifyPrefs, Router, digest, heavyweight, parse_windows, window_text


def alert(kind="zone_touched", symbol="SBIN", ts=1000, **extra):
    return {"kind": kind, "symbol": symbol, "ts": ts, "time": "10:00", "text": "t", **extra}


def costs(net):
    return {"rows": {"options": {"cost_r": 0.1, "net_r": net}, "futures": {"cost_r": 0.1, "net_r": net}}}


AFTER_3PM = 1_765_791_000  # 2025-12-15 15:00 IST
SQUARE_OFF = AFTER_3PM + 25 * 60  # 15:25: the plan closes as it opens


@pytest.mark.parametrize("a, tier", [
    (alert(plan="p", grade="A", zone_id="z", costs=costs(0.10)), "critical"),   # covers its costs, with margin
    (alert(plan="p", grade="A", zone_id="z", costs=costs(0.01)), "high"),       # inside the margin of error
    (alert(plan="p", grade="A", zone_id="z", costs=costs(-0.2)), "medium"),     # costs eat the edge: lost 0.3R a trade
    (alert(plan="p", grade="A", zone_id="z", costs=costs(0.0)), "medium"),      # nothing left after costs
    (alert(plan="p", grade="A", zone_id="z", costs=costs(-0.2), ts=AFTER_3PM), "medium"),
    (alert(plan="p", grade="A", zone_id="z", costs=costs(-0.2),
           option={"liquidity": "thin", "liquidity_why": "no two-sided quote"}), "medium"),
    (alert(plan="p", grade="A", zone_id="z", ts=SQUARE_OFF - 60), "high"),     # 15:24, not priced: still tradeable
    (alert(plan="p", grade="A", zone_id="z", costs=costs(0.10), ts=SQUARE_OFF), "low"),  # nothing left to trade
    (alert(plan="p", grade="A", zone_id="z"), "high"),                          # costs not priced
    (alert(plan="p", grade="A", zone_id="z", costs=costs(0.10), ts=AFTER_3PM), "high"),  # too late to work
    (alert(plan="p", grade="A", zone_id="z", costs=costs(0.10),
           option={"liquidity": "thin", "liquidity_why": "no two-sided quote"}), "high"),
    (alert(plan="p", grade="A", zone_id="z", costs=costs(0.10), option={"iv": 31.0}), "high"),  # volatility too high
    (alert(plan="p", grade="B", zone_id="z"), "low"),
    (alert(plan="p", grade="C", zone_id="z"), "low"),
    (alert(), "low"),                                              # a touch the card is not trading
    (alert(symbol="NIFTY", plan="p", grade="A"), "low"),           # zones lost money on indices
    (alert("sweep", symbol="NIFTY", severity="high"), "low"),        # tested: no reversal edge on an index
    (alert("sweep", symbol="HDFCBANK", severity="high"), "low"),     # a heavyweight's sweep: its index did not follow
    (alert("sweep", symbol="IDEA", severity="high"), "low"),
    (alert("sweep", symbol="NIFTY", severity="info"), "low"),
    (alert("breakout", symbol="BANKNIFTY"), "medium"),               # the index followed by 1-2 bp, not significant
    (alert("breakout", symbol="HDFCBANK"), "medium"),
    (alert("breakout", symbol="IDEA"), "low"),
    (alert("CHoCH", symbol="NIFTY"), "low"),
    (alert("CHoCH", symbol="SBIN"), "low"),
    (alert("BOS", symbol="SBIN"), "low"),
    (alert("zone_created"), "low"),
])
def test_tier_rules(a, tier):
    tagged = Classifier().tag(a)
    assert tagged["tier"] == tier and tagged["why"]


def test_only_grade_a_plans_buzz_at_the_default_level():
    """Every other alert kind was tested and none moved the price its way by more than a fraction of a round trip,
    so at the default level (high) only grade-A plans reach the phone: before the square-off, and not when the
    app's own estimate says costs take the whole edge."""
    c = Classifier()
    others = [alert("sweep", symbol=s, severity=sev) for s in ("NIFTY", "SENSEX", "HDFCBANK", "IDEA")
              for sev in ("high", "info")]
    others += [alert(k, symbol=s) for k in ("breakout", "CHoCH", "BOS") for s in ("NIFTY", "HDFCBANK", "IDEA")]
    others += [alert(k, zone_id="z9") for k in ("zone_created", "zone_broken")] + [alert(plan="p", grade="B")]
    assert all(c.tag(a)["tier"] in ("low", "medium") for a in others)
    assert c.tag(alert(plan="p", grade="A", zone_id="z", costs=costs(0.01)))["tier"] == "high"
    assert c.tag(alert(plan="p", grade="A", zone_id="z", costs=costs(-0.2)))["tier"] == "medium"
    assert c.tag(alert(plan="p", grade="A", zone_id="z", costs=costs(0.10), ts=SQUARE_OFF))["tier"] == "low"


def test_each_tested_alert_says_what_the_test_found():
    from obscan.evidence import ALERT_TESTS
    from obscan.priority import tested

    why = Classifier().tag(alert("sweep", symbol="NIFTY", severity="high"))["why"]
    (m1, se1), (m2, se2), _, _ = ALERT_TESTS["index_sweep"]
    assert why.startswith("major sweep on an index: tested, no reversal edge")
    assert f"{m1:+.1f} bp, SE {se1:.1f}" in why and f"NIFTY the year before {m2:+.1f} bp, SE {se2:.1f}" in why
    assert "the year before" in tested("stock_sweep", "x") and "NIFTY" not in tested("stock_sweep", "x")
    for key, (design, earlier, what, sample) in ALERT_TESTS.items():
        assert len(design) == len(earlier) == 2 and design[1] > 0 and earlier[1] > 0 and what and sample, key
        # none of them is a tradable edge: every mean is within a few bp of zero, below a 5.5 bp cash round trip
        assert abs(design[0]) < 5.5 and abs(earlier[0]) < 5.5, key


def test_a_broken_plan_zone_is_reported_as_stopped_out():
    c = Classifier()
    c.tag(alert(plan="p", grade="A", zone_id="z1"))
    c.tag(alert(plan="p", grade="C", zone_id="z2"))
    broken = c.tag(alert("zone_broken", zone_id="z1"))
    assert broken["tier"] == "high" and "stopped out" in broken["why"]
    assert c.tag(alert("zone_broken", zone_id="z2"))["tier"] == "low"
    assert c.tag(alert("zone_broken", zone_id="z1"))["tier"] == "low"  # reported once


def test_a_broken_zone_is_no_louder_than_its_plans_touch():
    """A plan whose touch did not buzz (costs ate the edge, or it came at the square-off) does not buzz when it
    is stopped out either: the user never heard of it."""
    c = Classifier("futures")
    c.tag(alert(plan="p", grade="A", zone_id="cheap", costs=costs(-0.2)))
    c.tag(alert(plan="p", grade="A", zone_id="late", costs=costs(0.10), ts=SQUARE_OFF))
    c.tag(alert(plan="p", grade="A", zone_id="loud", costs=costs(0.10)))
    cheap, late = c.tag(alert("zone_broken", zone_id="cheap")), c.tag(alert("zone_broken", zone_id="late"))
    assert cheap["tier"] == late["tier"] == "low"
    assert "stopped out" in cheap["why"] and "its touch was medium" in cheap["why"]
    assert "its touch was low" in late["why"]
    assert c.tag(alert("zone_broken", zone_id="loud"))["tier"] == "high"


def test_the_square_off_follows_the_session_close():
    """A shortened session (a special session closing at 13:00) squares off five minutes before its own close, as
    the backtest and the forward test close a plan."""
    from obscan.evaluate import EvalConfig
    noon = AFTER_3PM - 3 * 3600  # 12:00 IST
    short = Classifier("futures", close_min=13 * 60)
    assert short.square_off_min == 13 * 60 - EvalConfig().exit_before_close_min
    before = short.tag(alert(plan="p", grade="A", zone_id="z", costs=costs(0.10), ts=noon + 54 * 60))
    assert before["tier"] == "critical"
    late = short.tag(alert(plan="p", grade="A", zone_id="z", costs=costs(0.10), ts=noon + 55 * 60))
    assert late["tier"] == "low" and "12:55 square-off" in late["why"] and "made 0R" in late["why"]
    assert Classifier().square_off_min == 15 * 60 + 25


def test_a_cost_negative_touch_says_what_such_alerts_lost():
    from obscan.evidence import COST_NEGATIVE_A
    for instrument, measured in (("futures", "futures"), ("cash", "cash"), ("options", "futures")):
        why = Classifier(instrument).tag(alert(plan="p", grade="A", zone_id="z", costs={"rows": {instrument: {
            "cost_r": 0.4, "net_r": -0.25}}}))["why"]
        mean, se, _ = COST_NEGATIVE_A[measured]
        assert f"{instrument} costs exceed its edge" in why and "est. -0.25R" in why
        assert f"lost {-mean:.2f}R ± {se:.2f} a trade after {measured} costs" in why


def test_heavyweight_threshold():
    assert heavyweight("HDFCBANK")[1] > 0.05
    assert heavyweight("TATASTEEL") is None and heavyweight("IDEA") is None


def test_router_level_core_and_mute():
    r = Router(NotifyPrefs("high", core=frozenset({"SBIN"}), muted=frozenset({"ITC"})))
    medium = {**alert(), "tier": "medium", "why": "w"}
    assert r.decide(medium).send  # core: one step louder
    assert not Router(NotifyPrefs("high")).decide(medium).send
    low = {**alert(symbol="INFY"), "tier": "low"}
    d = Router(NotifyPrefs("high")).decide(low)
    assert not d.send and "below your level" in d.reason
    crit = {**alert(symbol="ITC"), "tier": "critical"}
    assert "muted" in r.decide(crit).reason
    with pytest.raises(ValueError):
        NotifyPrefs("loud")
    with pytest.raises(ValueError):
        NotifyPrefs(max_per_hour=0)


def test_critical_needs_the_estimate_to_clear_one_standard_error():
    from obscan.evidence import GRADE_EDGE_SE
    from obscan.priority import CRITICAL_MARGIN_R

    assert CRITICAL_MARGIN_R == max(GRADE_EDGE_SE["A"], 0.03)
    over = Classifier().tag(alert(plan="p", grade="A", zone_id="z", costs=costs(CRITICAL_MARGIN_R + 0.005)))
    under = Classifier().tag(alert(plan="p", grade="A", zone_id="z", costs=costs(CRITICAL_MARGIN_R - 0.005)))
    assert over["tier"] == "critical"
    assert under["tier"] == "high" and "margin of error" in under["why"]


def test_options_above_the_volatility_ceiling_are_never_critical():
    from obscan.priority import OPTION_IV_CEILING

    hot = alert(plan="p", grade="A", zone_id="z", costs=costs(0.2), option={"liquidity": "ok", "iv": OPTION_IV_CEILING})
    tagged = Classifier("options").tag(hot)
    assert tagged["tier"] == "high" and "volatility" in tagged["why"]
    calm = {**hot, "option": {"liquidity": "ok", "iv": OPTION_IV_CEILING - 5}}
    assert Classifier("options").tag(calm)["tier"] == "critical"
    assert Classifier("futures").tag(hot)["tier"] == "critical"  # futures do not carry the option's volatility


def test_router_cooldown_dedupe_cap_and_critical_bypass():
    r = Router(NotifyPrefs("low", cooldown_min=5, max_per_hour=3))
    a = {**alert(zone_id="z"), "tier": "high"}
    assert r.decide(a).send
    assert "duplicate" in r.decide({**a, "ts": 1100}).reason
    other = {**alert("sweep", ts=1200), "tier": "high"}
    assert "cooldown" in r.decide(other).reason
    assert r.decide({**other, "ts": 1000 + 301}).send
    assert r.decide({**alert(symbol="INFY", ts=1400), "tier": "low"}).send
    capped = r.decide({**alert(symbol="TCS", ts=1500), "tier": "medium"})
    assert not capped.send and "hourly cap" in capped.reason
    assert r.decide({**alert(symbol="LT", ts=1600), "tier": "critical"}).send  # critical skips the cap
    assert r.decide({**alert(symbol="TCS", ts=1000 + 3600 + 302), "tier": "medium"}).send  # an hour later
    held = r.take_held()
    assert len(held) == 2 and not r.held


def test_same_level_on_two_timeframes_is_one_alert():
    """The opening-range high swept on the 5m and the 15m chart is one event, not two buzzes."""
    r = Router(NotifyPrefs("low", cooldown_min=0))
    five = {**alert("breakout", symbol="SBIN", tf=5, level=812.4, source="PDH"), "tier": "high"}
    fifteen = {**five, "tf": 15}
    assert r.decide(five).send
    assert "duplicate" in r.decide(fifteen).reason
    assert r.decide({**five, "level": 815.0, "ts": 1010}).send  # a different level is a new event


def test_one_sweep_seen_on_two_charts_buzzes_once_even_at_different_levels():
    """On 14 Dec 2026 the 5m chart swept the opening-range low and the 15m bar, closing up to 10 minutes later,
    swept a different level at the same extreme. One move, one buzz; a new extreme is a new event."""
    r = Router(NotifyPrefs("low", cooldown_min=0))
    five = {**alert("sweep", symbol="SBIN", tf=5, level=801.0, source="ORL", extreme=799.85, direction="bull"),
            "tier": "high"}
    fifteen = {**five, "tf": 15, "level": 800.4, "source": "EQL", "ts": five["ts"] + 600}
    assert r.decide(five).send
    assert "duplicate" in r.decide(fifteen).reason
    assert r.decide({**five, "extreme": 797.1, "ts": five["ts"] + 660}).send


def test_the_indices_moving_together_buzz_once():
    r = Router(NotifyPrefs("low", cooldown_min=0))
    nifty = {**alert("breakout", symbol="NIFTY", ts=10_000, level=26010.0, direction="bear"), "tier": "medium"}
    assert r.decide(nifty).send
    together = r.decide({**nifty, "symbol": "SENSEX", "level": 85100.0, "ts": 10_060})
    assert not together.send and "same move as NIFTY" in together.reason and "together" in together.reason
    assert r.decide({**nifty, "symbol": "BANKNIFTY", "direction": "bull", "ts": 10_090}).send  # the other way
    assert r.decide({**nifty, "symbol": "FINNIFTY", "ts": 10_000 + 301}).send  # five minutes on: a new move
    assert r.decide({**alert("breakout", symbol="SBIN", ts=10_100, direction="bear"), "tier": "medium"}).send


def test_router_snooze_and_level_change():
    r = Router(NotifyPrefs("low"))
    r.snooze("SBIN", 2000)
    assert "snoozed" in r.decide({**alert(), "tier": "critical"}).reason
    assert r.decide({**alert(ts=2001), "tier": "critical"}).send
    r.set_level("critical")
    assert r.prefs.level == "critical" and not r.decide({**alert(symbol="X", ts=3000), "tier": "high"}).send


def test_digest_text():
    assert digest([]) == "Nothing was held back."
    items = [{**alert(ts=i), "tier": t} for i, t in enumerate(["low", "high", "high", "medium"] * 3)]
    text = digest(items, limit=3)
    assert text.startswith("Held back: 6 high, 3 medium, 3 low") and text.endswith("... and 9 more")
    assert text.splitlines()[1].endswith("t") and "[high]" in text.splitlines()[1]


def test_time_windows_parse_and_set_the_level():
    windows = parse_windows("12:00-13:00 critical, 15:15-15:30 off")
    assert windows == ((720, 780, "critical"), (915, 930, "off"))
    assert window_text(windows) == ["12:00-13:00 critical", "15:15-15:30 off"]
    assert parse_windows([(600, 660, "high")]) == ((600, 660, "high"),) and parse_windows("") == ()
    for bad in ("noon critical", "13:00-12:00 high", "10:00-11:00 loud"):
        with pytest.raises(ValueError):
            parse_windows(bad)
    prefs = NotifyPrefs("low", windows=windows)
    lunch = AFTER_3PM - 3 * 3600 + 1800  # 12:30 IST
    assert prefs.level_at(lunch) == ("critical", "12:00-13:00 critical")
    assert prefs.level_at(AFTER_3PM) == ("low", None)
    r = Router(prefs)
    assert "below your level (critical and up during 12:00-13:00 critical)" in r.decide(
        {**alert(ts=lunch), "tier": "high"}).reason
    assert "quiet hours" in r.decide({**alert(ts=AFTER_3PM + 20 * 60), "tier": "critical"}).reason


def test_critical_has_its_own_cap_and_overflow_goes_to_the_digest():
    r = Router(NotifyPrefs("low", critical_per_hour=2))
    sent = [r.decide({**alert(symbol=s, ts=1000 + i), "tier": "critical"}).send for i, s in enumerate("ABC")]
    assert sent == [True, True, False]
    assert "critical cap of 2" in r.decide({**alert(symbol="D", ts=1010), "tier": "critical"}).reason
    assert [a["symbol"] for a in r.held] == ["C", "D"]
    assert r.decide({**alert(symbol="E", ts=1000 + 3600), "tier": "critical"}).send  # the hour rolled over


def test_digest_is_pushed_on_the_users_cadence():
    r = Router(NotifyPrefs("low", cooldown_min=10, digest_min=15))
    assert r.decide({**alert(ts=1000), "tier": "high"}).send
    assert not r.decide({**alert("sweep", ts=1060), "tier": "high"}).send  # cooldown: held
    assert r.digest_due(1100) is None           # first call starts the clock
    assert r.digest_due(1100 + 14 * 60) is None
    held = r.digest_due(1100 + 15 * 60)
    assert [a["kind"] for a in held] == ["sweep"] and not r.held
    assert r.digest_due(1100 + 30 * 60) is None  # nothing held: nothing pushed
    assert Router(NotifyPrefs()).digest_due(10**9) is None  # 0 = only on request
    with pytest.raises(ValueError, match="digest"):
        NotifyPrefs(digest_min=7)
    with pytest.raises(ValueError, match="caps"):
        NotifyPrefs(critical_per_hour=0)
