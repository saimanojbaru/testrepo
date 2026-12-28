"""Plain words for a newcomer (0.12.0): the guide, an alert's plan said as buy or sell, and that the plain line reaches
every place an alert is shown while the stored alert, the journal and the forward test stay exactly as they were."""
import asyncio
import json
import re
from pathlib import Path

from obscan.config import ScannerConfig
from obscan.controller import Controller, config_hash
from obscan.evidence import GRADE_EDGE_R, VOL_POINT_R_MEDIAN
from obscan.guide import (
    SCREEN_KEYS,
    TAB_PURPOSE,
    grades_text,
    guide_payload,
    plain_plan,
    start_text,
    with_plain,
    words_text,
)
from obscan.journal import Journal
from obscan.live import scanner_config
from obscan.protocol import LOOKS
from obscan.runtime import Hub, IdleFeed, Runtime
from obscan.settings import Settings, SettingsStore
from tests.fakes import FakeHttp

WEB = Path(__file__).resolve().parents[1] / "obscan" / "web"
PLAN = {"kind": "zone_touched", "ts": 0, "time": "13:11", "symbol": "JSWSTEEL", "direction": "bear",
        "entry": 1310.25, "stop": 1316.5, "target": 1297.75, "tier": "high", "grade": "A"}


def test_a_buy_plan_says_buy_where_to_get_in_and_out_and_what_it_risks_a_share():
    assert plain_plan("bull", 100.0, 98.0, 104.0) == (
        "Buy idea: get in near ₹100.00, get out at ₹98.00 if wrong (-₹2.00 a share), take profit at ₹104.00 "
        "(+₹4.00 a share). In options: buy a call (CE) and exit it when the stock reaches these prices. "
        "Paper only for now.")


def test_a_sell_plan_says_sell_and_names_the_put():
    line = plain_plan("bear", 1310.25, 1316.5, 1297.75)
    assert line.startswith("Sell idea: get in near ₹1,310.25, get out at ₹1,316.50 if wrong (-₹6.25 a share), ")
    assert "take profit at ₹1,297.75 (+₹12.50 a share)" in line and "buy a put (PE)" in line


def test_a_plan_away_from_its_zone_says_it_waits_for_the_price_to_come_back():
    line = plain_plan("bull", 14405.35, 14350.0, 14515.05, waits=True)
    assert line.startswith("Buy idea, only if the price comes back to ₹14,405.35: get out at ₹14,350.00 if wrong")


def test_no_plain_line_without_a_side_an_entry_or_a_stop():
    assert plain_plan("neutral", 100.0, 99.0, 102.0) is None
    assert plain_plan("bull", None, 99.0, 102.0) is None
    assert plain_plan("bull", 100.0, None, 102.0) is None
    assert plain_plan("bull", 100.0, 99.0, None) == (
        "Buy idea: get in near ₹100.00, get out at ₹99.00 if wrong (-₹1.00 a share). In options: buy a call (CE) "
        "and exit it when the stock reaches these prices. Paper only for now.")


def test_with_plain_adds_the_line_to_a_copy_and_leaves_other_alerts_alone():
    shown = with_plain(PLAN)
    assert shown["plain"].startswith("Sell idea: get in near ₹1,310.25") and "plain" not in PLAN
    sweep = {"kind": "sweep", "direction": "bull", "text": "Swept the high"}
    assert with_plain(sweep) is sweep  # no plan: nothing to translate


def test_the_guide_names_every_screen_and_quotes_the_measured_numbers():
    g = guide_payload()
    assert [s["key"] for s in g["screens"]] == list(SCREEN_KEYS)
    # the screens in the tabs' order (0.22.0): Signals, Events, then Market's two and Zones' four
    assert SCREEN_KEYS[:8] == ("signals", "news", "market", "flow", "board", "chart", "side", "research")
    assert all(s["title"] and s["text"].endswith(".") for s in g["screens"])
    words = {w["term"]: w["text"] for w in g["words"]}
    assert f"about {VOL_POINT_R_MEDIAN:.2f}R" in words["Implied volatility (IV)"]
    assert f"+{GRADE_EDGE_R['A']:.2f}R" in words["Grade A, B, C"]
    assert f"after {LOOKS[0]} grade-A trades" in words["Forward test"] and "13 Dec 2026" in words["Forward test"]
    assert len(words) >= 25 and all(text.endswith(".") for text in words.values())
    assert any("Press and hold" in line for line in g["start"])  # how to reach the hints on a phone


def test_every_phone_tab_says_in_one_short_line_what_it_is_for():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    shown = dict(re.findall(r'data-view="(\w+)"[^>]*?data-purpose="([^"]+)"', html))
    assert shown == TAB_PURPOSE  # the bottom bar carries the guide's lines word for word
    assert tuple(TAB_PURPOSE) == SCREEN_KEYS[:8]  # one for each of the eight screens, in the bars' order
    assert all(len(line) <= 46 and not line.endswith(".") for line in TAB_PURPOSE.values())  # one line at 320 px
    top = {b["label"] for b in guide_payload()["top_bar"]}
    assert {"Tab name (phone)", "Paper only"} <= top  # the guide explains the bar a phone shows


def test_every_term_the_phone_screens_use_has_a_plain_meaning():
    # The terms the 0.12.0 measurement of the phone screens found shown without an explanation.
    terms = {w["term"] for w in guide_payload()["words"]}
    needed = {"Zone (demand, supply)", "R", "2R, as tested", "Grade A, B, C", "Critical, high, medium, low", "VWAP",
              "Breadth", "Call (CE), put (PE)", "Implied volatility (IV)", "India VIX", "Open interest (OI), walls",
              "Max pain, straddle", "Spread, bps", "Forward test", "Held-out", "Edge", "± (margin of error)",
              "Sweep", "Expiry", "Practice", "After costs", "Risk profile", "Entry, stop, target",
              # and the ones the screens still use that a glossary search did not find
              "Delta, gamma", "Pin", "Tick, fill", "Expectancy", "|z|", "Clustered", "Correlation", "Design year",
              "Protocol, registration", "Gaps, corporate actions", "Cooldown, digest", "Measured, estimate"}
    assert needed <= terms, needed - terms


def test_words_text_finds_one_term_or_lists_them_all():
    assert words_text("vwap").startswith("VWAP: The day's average traded price")
    assert words_text("iv").startswith("Implied volatility (IV): ")
    assert words_text("nothing-like-this").startswith("No term matches")
    assert words_text(None).count("\n") >= 25


def test_start_text_reads_without_jargon_and_points_to_the_record():
    text = start_text()
    assert "Buy idea" in text and "Practice record" in text and "forward test" in text
    for word in ("expectancy", "|z|", "clustered", "held-out", "bps"):
        assert word not in text


def test_alerts_carry_their_plain_line_on_every_screen_path_but_not_in_store_or_journal(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")

    async def body():
        controller = Controller(store=store, http=FakeHttp({}))
        await controller.start()
        rt = controller.runtime
        rt.alerts.append(dict(PLAN))
        listed = (await controller.dispatch("GET", "/api/alerts"))["alerts"][-1]
        assert listed["plain"].startswith("Sell idea: get in near ₹1,310.25")
        assert controller.hello()["alerts"][-1]["plain"] == listed["plain"]
        assert "plain" not in rt.alerts[-1]
        guide = await controller.dispatch("GET", "/api/guide")
        assert guide["screens"] and guide["words"] and guide["start"]
        view = await controller.dispatch("GET", "/api/settings")
        assert view["registered"] == "2026-12-13"
        await controller.stop()

    asyncio.run(body())


def test_a_delivered_alert_is_broadcast_with_its_plain_line_and_journaled_without_it(tmp_path):
    hub = Hub()
    q = hub.register()
    journal = Journal(tmp_path / "journal")
    runtime = Runtime(IdleFeed(["JSWSTEEL"]), ScannerConfig(), 60, hub=hub, journal=journal)
    runtime._deliver(dict(PLAN))
    sent = json.loads(q.get_nowait())
    assert sent["type"] == "alert" and sent["alert"]["plain"].startswith("Sell idea")
    files = sorted((tmp_path / "journal").glob("*.jsonl"))
    rows = [json.loads(line) for f in files for line in f.read_text().splitlines()]
    alerts = [r for r in rows if r.get("kind") == "alert"]
    assert alerts and all("plain" not in json.dumps(r) for r in alerts)


def test_settings_marks_as_tested_rules_exactly_the_fields_the_config_hash_covers():
    js = (WEB / "settings.js").read_text(encoding="utf-8")
    fields = re.search(r"const RULE_FIELDS = \[([^\]]+)\]", js)
    assert fields is not None
    marked = re.findall(r'"(\w+)"', fields.group(1))
    paths = {"setTimeframes": ("timeframes", (5,)), "setAlertScore": ("alert_score", 70),
             "ntInstrument": ("notify.instrument", "cash"), "ntTradeValue": ("notify.trade_value", 300000),
             "ntSpread": ("notify.max_spread_pct", 9.0)}
    assert marked == list(paths)

    def hashed(s: Settings) -> str:
        return config_hash(scanner_config(s), s, s.alert_score)

    base = Settings()
    for path, value in paths.values():  # each marked field moves the hash
        assert hashed(_with(base, path, value)) != hashed(base), path
    for path, value in (("symbols", ("SBIN",)), ("notify.risk_per_trade", 2500), ("notify.profile", "careful"),
                        ("notify.level", "critical"), ("index_members", not base.index_members)):
        assert hashed(_with(base, path, value)) == hashed(base), path  # and nothing else in Settings does
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for element in paths:
        assert re.search(rf'id="{element}"[^>]*data-rule', html), element


def _with(s: Settings, path: str, value: object) -> Settings:
    from dataclasses import replace
    head, _, tail = path.partition(".")
    if tail:
        return replace(s, **{head: replace(getattr(s, head), **{tail: value})})
    return replace(s, **{head: value})


def test_telegram_start_speaks_plainly_and_guide_and_words_answer():
    from obscan.telegram import HELP, TelegramBot, TelegramClient

    bot = TelegramBot(TelegramClient("123456789:AAH" + "x" * 32, FakeHttp()), "4242", lambda: None)

    def ask(text: str) -> str:
        update = {"update_id": 1, "message": {"chat": {"id": 4242, "first_name": "Me"}, "text": text}}
        return asyncio.run(bot._reply(update))

    start = ask("/start")
    assert start.startswith("Start here") and "Buy idea" in start and "/guide" in start and "expectancy" not in start
    assert ask("/guide").startswith("What each screen is for") and "Alerts: Every buzz of the day." in ask("/guide")
    assert ask("/words vwap").startswith("VWAP: ") and ask("/words").count("\n") >= 25
    assert "/guide" in HELP and "/words" in HELP and ask("/help") == HELP


def test_telegram_alert_puts_the_plain_line_under_the_headline():
    from obscan.telegram import format_alert

    text = format_alert({**PLAN, "text": "Price in fresh 5m supply 1309.90-1315.90", "plan": "Grade A · stop 1316.50"})
    head, plain, plan = text.split("\n")[:3]
    assert head.endswith("JSWSTEEL: Price in fresh 5m supply 1309.90-1315.90")
    assert plain.startswith("Sell idea: get in near ₹1,310.25") and plan == "Grade A · stop 1316.50"


def test_the_record_says_the_margin_needs_two_days_instead_of_showing_zero():
    from obscan.journal import option_record_text, record_text

    one_day = {"n": 3, "days": 1, "win": 2 / 3, "avg_r": 1.0, "se": 0.0}
    text = record_text({"A": one_day, "all": one_day})
    assert "±0.00" not in text and "avg +1.00R (margin of error needs trades from 2+ days)" in text
    assert "±0.40" in record_text({"A": {**one_day, "days": 2, "se": 0.4}, "all": {**one_day, "days": 2, "se": 0.4}})
    assert "±0.00" not in option_record_text({"A": one_day})


def test_a_stock_card_carries_its_plan_in_plain_words_and_waits_away_from_the_zone():
    from obscan.insights import Setup
    from obscan.pulse import setup_dict

    base = {"symbol": "MARUTI", "price": 14601.0, "bias": "bull", "bias_score": 2, "reasons": (), "grade": "A",
            "action": "", "entry": 14405.35, "stop": 14350.0, "target": 14515.05, "targets": (), "rr": None,
            "zone": None, "checks": ()}
    away = setup_dict(Setup(**base, state="caution", distance_pct=1.3))
    assert away["plain"].startswith("Buy idea, only if the price comes back to ₹14,405.35")
    inside = setup_dict(Setup(**{**base, "entry": 14600.0}, state="in_zone", distance_pct=0.0))
    assert inside["plain"].startswith("Buy idea: get in near ₹14,600.00")
    assert setup_dict(Setup(**{**base, "bias": "neutral"}, state="no_zone"))["plain"] is None


# ----- 0.16.0: the grades, explained where they are shown -----------------------------------------------------
def test_the_grade_sheet_puts_each_grade_in_words_and_rupees_from_the_evidence():
    from obscan.evidence import GRADE_A_NET, GRADE_N
    from obscan.guide import grade_sheet
    from obscan.insights import CHECK_LABELS

    sheet = grade_sheet()
    assert [g["grade"] for g in sheet["grades"]] == ["A", "B", "C"] and "not a buy signal" in sheet["lead"]
    for g in sheet["grades"]:
        assert f"₹{GRADE_EDGE_R[g['grade']] * 1000:,.0f} for every ₹1,000 risked" in g["before"]
        assert f"{GRADE_N[g['grade']]:,} past trades" in g["before"]
    assert f"−₹{abs(GRADE_A_NET['futures'][0]) * 1000:,.0f} per ₹1,000" in sheet["after_costs"]
    assert [c["key"] for c in sheet["checks"]] == list(CHECK_LABELS) and len(sheet["tiers"]) == 4
    assert guide_payload()["grades"] == sheet and "13:00" in sheet["grades"][0]["rule"]


def test_why_a_setup_has_its_grade_is_the_grade_rule_read_out_for_every_combination_of_checks():
    import itertools

    from obscan.guide import grade_reason
    from obscan.insights import Check, grade_of

    keys = ("time", "tf_low", "vwap", "room", "fresh")
    for oks in itertools.product((True, False, None), repeat=len(keys)):
        checks = tuple(Check(k, ok) for k, ok in zip(keys, oks, strict=True))
        assert grade_reason(c.key for c in checks if c.ok).endswith(f"grade {grade_of(checks)}.")
    assert grade_reason(["tf_low", "vwap", "fresh"]) == (
        "2 of the 3 core checks, but before 13:00 (A needs the afternoon), so grade B.")


def test_telegram_explains_the_grades_and_every_plan_alert_says_its_grade_in_words():
    from obscan.telegram import HELP, START, format_alert

    bot_text = grades_text()
    assert bot_text.startswith("What the grades mean") and "A (top)" in bot_text and "R, in rupees" in bot_text
    assert "/grades" in HELP and "/grades" in START
    plain = format_alert({**PLAN, "text": "Price in fresh 5m supply", "plan": "Grade A · stop 1316.50"}).split("\n")[1]
    assert plain.endswith("Grade A is the top of three: a ranking, not a buy signal (/grades).")


def test_why_13_00_shows_the_hours_behind_the_afternoon_check_and_keeps_the_line():
    from obscan.evidence import AFTERNOON_SPLIT, EDGE_BY_HOUR, evidence_payload
    from obscan.guide import CHECKS_PLAIN, grade_sheet, why_time
    from obscan.insights import AFTERNOON_SEC
    from obscan.telegram import HELP, MAX_MESSAGE, TelegramBot, TelegramClient

    w = why_time()
    assert AFTERNOON_SEC == 13 * 3600 and w["title"] == "Why 13:00?" and grade_sheet()["why_time"] == w
    assert [h["from"] for h in w["hours"]] == [x[0] for x in EDGE_BY_HOUR] and len(w["hours"]) == 7
    assert sum(h["n"] for h in w["hours"]) == AFTERNOON_SPLIT["before"][2] + AFTERNOON_SPLIT["after"][2] == 19_698
    assert [h["afternoon"] for h in w["hours"]] == [False] * 4 + [True] * 3
    assert w["hours"][0]["rupees"] == "about ₹0" and w["hours"][3]["rupees"] == "+₹113"
    assert "+₹80 against +₹44" in w["text"] and "(±₹22): a lean, not a law" in w["text"]
    assert "moving the line after seeing these numbers would fit it to the past" in w["note"]
    time_text = dict((k, text) for k, _name, text in CHECKS_PLAIN)["time"]
    assert "13:00 or later" in time_text and "(Why 13:00?)" in time_text
    assert evidence_payload()["hours"][3] == {"from": "12:00", "to": "13:00", "mean_r": 0.113, "se": 0.027, "n": 2612}
    sheet, why = grades_text(), grades_text("why")
    assert "Why 13:00? Send /grades why." in sheet and why.startswith("Why 13:00?") and "12:00-13:00" in why
    assert len(sheet) <= MAX_MESSAGE and len(why) <= MAX_MESSAGE and grades_text("afternoon") == why
    assert "/grades why" in HELP and grades_text("WHY") == why and grades_text("nonsense") == sheet
    bot = TelegramBot(TelegramClient("123456789:AAH" + "x" * 32, FakeHttp()), "4242", lambda: None)
    ask = {"message": {"chat": {"id": 4242}, "text": "/grades why"}}
    assert bot.handle_update(ask) == why


def test_every_grade_letter_on_screen_says_what_it_means():
    js = {name: (WEB / f"{name}.js").read_text(encoding="utf-8") for name in ("app", "board", "card", "market")}
    assert all('class="grade g${' not in js[n] for n in ("app", "board"))  # lists use gradeBadge: a hint on hold
    assert "gradeHint" in js["board"] and "export function gradeBadge" in js["market"]
    assert "data-grades" in js["card"] and "grade_why" in js["card"]  # the card's grade opens the sheet
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'data-gtab="grades"' in html and html.count("data-grades") == 1  # the guide tab and the Market link
    assert any("grade is not a buy signal" in line for line in guide_payload()["start"])
