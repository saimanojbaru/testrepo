import gzip
import json
import math
from urllib.parse import parse_qs, urlsplit

import pytest

from obscan.evidence import GRADE_EDGE_R
from obscan.net import BrokerError
from obscan.options import (
    YEAR_SEC,
    Contract,
    OptionDesk,
    Quote,
    bs_price,
    charges,
    choose_row,
    delta_theta,
    expiry_ts,
    gamma_vega,
    implied_vol,
    kite_contracts,
    option_text,
    overlay,
    pick,
    pin_of,
    sim_contracts,
    sim_quote,
    summary,
    upstox_contracts,
)
from tests.fakes import FakeHttp

NOW = expiry_ts("2026-12-14") - 6 * 3600  # 09:30 IST on a Monday
EXP = expiry_ts("2026-12-29")


def test_black_scholes_parity_iv_round_trip_and_greeks():
    t = 20 / 365
    call, put = bs_price(1000, 1000, t, 0.2, True), bs_price(1000, 1000, t, 0.2, False)
    assert call - put == pytest.approx(1000 - 1000 * math.exp(-0.065 * t))  # put-call parity
    assert implied_vol(call, 1000, 1000, t, True) == pytest.approx(0.2, abs=1e-6)
    assert implied_vol(0.01, 1000, 900, t, True) is None  # below intrinsic value
    assert implied_vol(0, 1000, 1000, t, True) is None
    d_call, theta = delta_theta(1000, 1000, t, 0.2, True)
    d_put, _ = delta_theta(1000, 1000, t, 0.2, False)
    assert 0.5 < d_call < 0.6 and d_call - d_put == pytest.approx(1.0) and theta < 0
    assert bs_price(1100, 1000, 0, 0.2, True) == 100 and bs_price(1100, 1000, 0, 0.2, False) == 0


def test_charges_by_hand():
    # 1 lot of 100 bought at 10, sold at 12: premium turnover 2,200 (FY2025-26 rates, obscan.costs).
    fees = 0.0003503 * 2200 + 0.000001 * 2200
    expected = 40 + 0.001 * 1200 + fees + 0.18 * (40 + fees) + 0.00003 * 1000
    assert charges(10, 12, 1, 100) == pytest.approx(expected)


def contract(kind="CE", strike=1460.0, expiry=EXP, key=None):
    return Contract(key or f"K{kind}{strike}", "RELIANCE", kind, strike, expiry, 500, f"RELIANCE {strike:g} {kind}")


def test_pick_nearest_expiry_atm_and_otm():
    chain = [contract(k, s, e) for k in ("CE", "PE") for s in (1440.0, 1460.0, 1480.0)
             for e in (EXP, EXP + 28 * 86400, NOW - 60)]
    calls = pick(chain, "CE", 1462, NOW)
    assert [(c.strike, c.expiry) for c in calls] == [(1460.0, EXP), (1480.0, EXP)]
    puts = pick(chain, "PE", 1462, NOW)
    assert [c.strike for c in puts] == [1460.0, 1440.0]
    assert [c.strike for c in pick(chain, "CE", 1490, NOW)] == [1480.0]  # nothing further out
    assert pick(chain, "CE", 0, NOW) == [] and pick([], "CE", 1460, NOW) == []


def quote_for(c, spread=0.5, vol=0.22, spot=1460.0):
    mid = bs_price(spot, c.strike, (c.expiry - NOW) / YEAR_SEC, vol, c.kind == "CE")
    return Quote(round(mid, 2), round(mid - spread / 2, 2), round(mid + spread / 2, 2), 1e6, 1e5)


def test_overlay_costs_in_r_and_lots():
    c = contract()
    tight = overlay(c, quote_for(c, 0.2), 1460, 1460, 1456, 1468, NOW, risk_per_trade=5000)
    wide = overlay(c, quote_for(c, 1.5), 1460, 1460, 1456, 1468, NOW, risk_per_trade=5000)
    assert tight["iv"] == pytest.approx(22.0, abs=0.2) and 0.5 < tight["delta"] < 0.6
    assert tight["at_stop"] < tight["at_entry"] < tight["at_target"]
    assert 0 < tight["cost_r"] < wide["cost_r"] and wide["rr_after_costs"] < tight["rr_after_costs"] < 2
    assert tight["lots"] == 5000 // tight["risk_lot"] and tight["costs_lot"] < tight["risk_lot"]
    assert tight["expiry"] == "29 Dec" and not tight["expiry_today"]
    put = contract("PE")
    bear = overlay(put, quote_for(put), 1460, 1460, 1464, 1452, NOW)
    assert bear["delta"] < 0 and bear["at_stop"] < bear["at_entry"] < bear["at_target"] and "lots" not in bear
    no_target = overlay(c, quote_for(c), 1460, 1460, 1456, None, NOW)
    assert no_target["at_target"] is None and "rr_after_costs" not in no_target
    stale = overlay(c, Quote(0.05, None, None), 1460, 1460, 1456, 1468, NOW)
    assert stale["iv"] is None and "No implied volatility" in stale["note"] and stale["spread"] is None
    today = contract(expiry=expiry_ts("2026-12-14"))
    assert overlay(today, quote_for(today), 1460, 1460, 1456, 1468, NOW)["expiry_today"]


def test_quote_mid_and_spread_fallbacks():
    assert Quote(10, 9.9, 10.1).mid == pytest.approx(10.0) and Quote(10, 9.9, 10.1).spread == pytest.approx(0.2)
    assert Quote(10, None, 10.1).mid == 10 and Quote(10, 10.2, 10.1).spread is None


UPSTOX_ROWS = [
    {"segment": "NSE_FO", "instrument_type": "CE", "underlying_symbol": "RELIANCE", "instrument_key": "NSE_FO|1",
     "strike_price": 1460.0, "expiry": 1798568999000, "lot_size": 500, "trading_symbol": "RELIANCE 1460 CE 29 DEC 26"},
    {"segment": "NSE_FO", "instrument_type": "FUT", "underlying_symbol": "RELIANCE", "instrument_key": "NSE_FO|2"},
    {"segment": "NSE_FO", "instrument_type": "PE", "underlying_symbol": "SBIN", "instrument_key": "NSE_FO|3",
     "strike_price": 800.0, "expiry": 1798568999000, "lot_size": 750},
    {"segment": "NSE_FO", "instrument_type": "PE", "underlying_symbol": "RELIANCE", "instrument_key": "NSE_FO|4"},
]
KITE_CSV = ("instrument_token,exchange_token,tradingsymbol,name,last_price,expiry,strike,tick_size,lot_size,"
            "instrument_type,segment,exchange\n"
            "1,1,NIFTY26D2225900CE,NIFTY,0,2026-12-22,25900,0.05,65,CE,NFO-OPT,NFO\n"
            "2,2,NIFTY26DECFUT,NIFTY,0,2026-12-29,0,0.05,65,FUT,NFO-FUT,NFO\n"
            "3,3,BAD,NIFTY,0,not-a-date,1,0.05,65,PE,NFO-OPT,NFO\n")


def test_contract_parsers():
    up = upstox_contracts(UPSTOX_ROWS, {"RELIANCE"})
    assert up == [Contract("NSE_FO|1", "RELIANCE", "CE", 1460.0, EXP, 500, "RELIANCE 1460 CE 29 DEC 26")]
    kite = kite_contracts(KITE_CSV, "NFO", {"NIFTY"})
    assert [(c.key, c.strike, c.expiry, c.lot) for c in kite] == [
        ("NFO:NIFTY26D2225900CE", 25900.0, expiry_ts("2026-12-22"), 65)]


def test_practice_chain():
    chain = sim_contracts("NIFTY", 25930, NOW)
    strikes = sorted({c.strike for c in chain})
    assert len(chain) == 26 and strikes[1] - strikes[0] == 100 and 25900 in strikes
    assert all(c.expiry == expiry_ts("2026-12-15") and c.lot == 65 for c in chain)  # NIFTY: weekly, Tuesday
    after_expiry = sim_contracts("NIFTY", 25930, expiry_ts("2026-12-15") + 60)
    assert after_expiry[0].expiry == expiry_ts("2026-12-22")
    stock = sim_contracts("RELIANCE", 1460, NOW)
    assert stock[0].lot == 350 and sorted({c.strike for c in stock})[1] - sorted({c.strike for c in stock})[0] == 5
    assert stock[0].expiry == expiry_ts("2026-12-29")  # stocks: monthly, the last Tuesday
    assert sim_contracts("RELIANCE", 1460, expiry_ts("2027-02-24"))[0].expiry == expiry_ts("2027-03-30")
    assert sim_contracts("SENSEX", 84000, NOW)[0].expiry == expiry_ts("2026-12-17")  # BSE: Thursday
    assert sim_contracts("BANKEX", 62000, NOW)[0].expiry == expiry_ts("2026-12-31")  # monthly, last Thursday
    assert sim_contracts("BANKNIFTY", 59000, NOW)[0].lot == 30
    q = sim_quote(chain[0], 25930, NOW)
    assert q.bid < q.ltp < q.ask


def test_desk_upstox_loads_once_a_day_and_caches_quotes():
    clock = {"now": NOW}
    calls = []

    def quotes(url, _data=None):
        keys = parse_qs(urlsplit(url).query)["instrument_key"][0].split(",")
        calls.append(keys)
        return {"status": "success", "data": {f"NSE_FO:{k}": {
            "instrument_token": k, "last_price": 30.0, "oi": 5, "volume": 7,
            "depth": {"buy": [{"price": 29.8, "quantity": 500}], "sell": [{"price": 30.2, "quantity": 500}]}}
            for k in keys}}

    rows = UPSTOX_ROWS + [{**UPSTOX_ROWS[0], "instrument_key": "NSE_FO|5", "strike_price": 1480.0}]
    http = FakeHttp({"NSE.json.gz": gzip.compress(json.dumps(rows).encode()), "/v2/market-quote/quotes": quotes})
    desk = OptionDesk("upstox", http, token="T", clock=lambda: clock["now"])
    plan = desk.plan("RELIANCE", "bull", 1462, 1462, 1458, 1470, {"RELIANCE"}, risk_per_trade=3000, grade="A")
    assert [c["key"] for c in plan["contracts"]] == ["NSE_FO|1", "NSE_FO|5"] and not plan["practice"]
    first = plan["contracts"][0]
    edge = GRADE_EDGE_R["A"]
    assert plan["edge_r"] == edge and first["ev_r"] == pytest.approx(edge - first["cost_r"], abs=0.006)
    assert plan["chosen"] == "NSE_FO|1" and first["moneyness"] == "ATM" and first["liquidity"] == "ok"
    assert plan["contracts"][0]["spread"] == pytest.approx(0.4) and plan["contracts"][0]["oi"] == 5
    desk.plan("RELIANCE", "bull", 1462, 1462, 1458, 1470, {"RELIANCE"})
    assert len(calls) == 1  # quotes cached for a few seconds
    clock["now"] += 10
    desk.plan("RELIANCE", "bull", 1462, 1462, 1458, 1470, {"RELIANCE"})
    assert len(calls) == 2
    assert sum(1 for c in http.calls if "NSE.json.gz" in c[1]) == 1  # master loaded once
    assert not any("BSE.json.gz" in c[1] for c in http.calls)  # no BSE index watched
    with pytest.raises(BrokerError, match="no PE options"):
        desk.plan("SBIX", "bear", 800, 800, 805, 790, {"RELIANCE"})


def test_desk_kite_and_missing_quotes():
    def quote(url, _data=None):
        keys = parse_qs(urlsplit(url).query)["i"]
        return {"status": "success", "data": {k: {"last_price": 100.0, "depth": {"buy": [], "sell": []}}
                                              for k in keys if "25900" in k}}

    csv_text = KITE_CSV + "4,4,NIFTY26D2226000CE,NIFTY,0,2026-12-22,26000,0.05,65,CE,NFO-OPT,NFO\n"
    http = FakeHttp({"/instruments/NFO": csv_text.encode(), "/quote": quote})
    desk = OptionDesk("kite", http, api_key="K", token="T", clock=lambda: NOW)
    plan = desk.plan("NIFTY", "bull", 25910, 25910, 25880, 25970, {"NIFTY"})
    assert [c["key"] for c in plan["contracts"]] == ["NFO:NIFTY26D2225900CE"] and plan["edge_r"] is None
    assert plan["contracts"][0]["bid"] is None and plan["contracts"][0]["spread"] is None
    auth = [c for c in http.calls if "/quote" in c[1]][0][3]
    assert auth["Authorization"] == "token K:T"
    empty = OptionDesk("kite", FakeHttp({"/instruments/NFO": csv_text.encode(),
                                         "/quote": {"status": "success", "data": {}}}),
                       api_key="K", token="T", clock=lambda: NOW)
    with pytest.raises(BrokerError, match="no quotes"):
        empty.plan("NIFTY", "bull", 25910, 25910, 25880, 25970, {"NIFTY"})


def sim_runtime():
    from obscan.config import ScannerConfig
    from obscan.feeds.simulator import SimulatedFeed
    from obscan.runtime import IdleFeed, Runtime

    feed = SimulatedFeed(symbols=["NIFTY", "SBIN", "INFY"], seed=3, warmup_days=0)
    rt = Runtime(IdleFeed(["NIFTY", "SBIN", "INFY"]), ScannerConfig(), 60)
    for b in feed.bars(3):
        rt.process(b)
    rt.options = OptionDesk("sim", clock=lambda: rt.scanner.engines["NIFTY"].last_ts)
    return rt


def test_an_index_has_levels_not_a_plan_and_a_stock_prices_its_plan():
    from obscan.options import NoPlan, option_inputs, option_text, price_inputs

    rt = sim_runtime()
    with pytest.raises(NoPlan, match="levels, not a plan"):  # F-76: nothing on an index is priced as a trade
        option_inputs(rt.scanner.engines["NIFTY"])
    for symbol in ("SBIN", "INFY"):
        engine = rt.scanner.engines[symbol]
        try:
            inputs = option_inputs(engine)
        except NoPlan as exc:
            assert "no plan right now" in str(exc)
            continue
        assert inputs["grade"] in "ABC" and inputs["source"] == "the card's plan"
        plan = price_inputs(rt.options, inputs, {symbol})
        assert plan["edge_r"] is not None and all("ev_r" in c for c in plan["contracts"] if "cost_r" in c)
        assert "measured edge" in option_text(plan)


def test_option_text_without_quotes_or_target():
    from obscan.options import option_text

    plan = {"practice": False, "symbol": "X", "kind": "CE", "edge_r": None,
            "levels": {"entry": 10.0, "stop": 9.0, "target": None, "source": "the card's plan"},
            "contracts": [{"label": "X 10 CE", "expiry": "29 Dec", "expiry_today": True, "mid": 1.0, "spread": None,
                           "lot": 100, "note": "No implied volatility from this price."}]}
    text = option_text(plan)
    assert "target none" in text and "EXPIRY TODAY" in text and "no bid/ask" in text and "No implied" in text
    assert "settles by delivery" in text  # a stock option held to the close is physically settled


def test_option_route_and_telegram_command():
    import asyncio

    from obscan.controller import ApiError, Controller
    from obscan.telegram import ChainRequest, OptionRequest, TelegramBot, TelegramClient
    from tests.test_telegram import TOKEN, message

    rt = sim_runtime()
    controller = Controller()
    controller.runtime = rt

    async def body():
        codes = []
        for path in ("/api/option/NOPE", "/api/option/NIFTY"):  # an index has no plan to price: 409
            with pytest.raises(ApiError) as info:
                await controller.dispatch("GET", path)
            codes.append(info.value.status)
        bot = TelegramBot(TelegramClient(TOKEN, FakeHttp()), "4242", lambda: rt)
        request = bot.handle_update(message("/option nifty"))
        assert isinstance(request, ChainRequest)  # /option on an index answers with its levels
        reply = await request.answer()
        assert reply.startswith("[Practice] NIFTY options") and "Levels, not a plan." in reply
        for symbol in ("SBIN", "INFY"):
            answer = bot.handle_update(message(f"/option {symbol}"))
            if isinstance(answer, OptionRequest):
                assert (await answer.answer()).startswith(f"[Practice] {symbol} ")
            else:
                assert "no plan right now" in answer
        assert bot.handle_update(message("/option")) == "Usage: /option SYMBOL"
        assert "not on the watchlist" in bot.handle_update(message("/option ZZZ"))
        rt.options = OptionDesk("upstox", FakeHttp({}), token="T", clock=lambda: NOW)
        broken = await bot.handle_update(message("/option NIFTY")).answer()
        assert broken.startswith("Option quotes unavailable")
        idle = TelegramBot(TelegramClient(TOKEN, FakeHttp()), "4242", lambda: None)
        assert idle.handle_update(message("/option NIFTY")) == "Starting..."
        return codes

    assert asyncio.run(body()) == [404, 409]


def test_overlay_states_costs_against_the_options_own_move_and_its_volatility_risk():
    c = contract()
    row = overlay(c, quote_for(c, 0.4), 1460, 1460, 1456, 1468, NOW)
    gross = row["at_entry"] - row["at_stop"]
    assert row["cost_r"] == pytest.approx(row["costs_lot"] / c.lot / gross, abs=0.02)  # costs over the 1R move
    t = (c.expiry - NOW) / YEAR_SEC
    _, vega = gamma_vega(1460, c.strike, t, row["iv"] / 100)
    assert row["vol_point_r"] == pytest.approx(vega / gross, abs=0.02) and row["vol_point_r"] > 0.5
    assert row["gamma_1pct"] > 0 and row["estimate"] and row["moneyness"] == "ATM" and row["liquidity"] == "ok"


def test_liquidity_flags_one_sided_or_wide_quotes():
    c = contract()
    one_sided = overlay(c, Quote(20.0, None, 20.5), 1460, 1460, 1456, 1468, NOW)
    assert one_sided["liquidity"] == "thin" and one_sided["liquidity_why"] == "no two-sided quote"
    wide = overlay(c, quote_for(c, 2.0), 1460, 1460, 1456, 1468, NOW, max_spread_pct=2.0)
    assert wide["spread_pct"] > 2 and wide["liquidity"] == "thin" and "limit 2%" in wide["liquidity_why"]


def test_the_alert_carries_the_atm_contract_when_it_trades_properly():
    atm = {"key": "A", "moneyness": "ATM", "cost_r": 0.4, "liquidity": "ok"}
    itm = {"key": "I", "moneyness": "ITM", "cost_r": 0.3, "liquidity": "ok"}
    thin_atm = {**atm, "liquidity": "thin"}
    assert choose_row([itm, atm])["key"] == "A"
    assert choose_row([thin_atm, itm])["key"] == "I"         # thin ATM: the cheapest liquid one
    assert choose_row([thin_atm])["key"] == "A"              # nothing liquid: still show something
    assert choose_row([{"key": "X"}]) is None
    plan = {"contracts": [itm, atm], "chosen": "A", "practice": True, "pin": None, "priced_at": 5}
    assert summary(plan)["key"] == "A" and summary(plan)["practice"] and summary({"contracts": []}) is None


def test_the_summary_keeps_the_plan_in_option_terms():
    c = contract()
    row = overlay(c, quote_for(c, 0.4), 1460, 1460, 1456, 1468, NOW)
    s = summary({"contracts": [row], "chosen": row["key"]})
    assert (s["at_entry"], s["at_stop"], s["at_target"]) == (row["at_entry"], row["at_stop"], row["at_target"])
    assert s["at_stop"] < s["at_entry"] < s["at_target"]  # a call: the stop below the entry, the target above


def test_expiry_day_pin_is_the_strike_with_most_open_interest():
    chain = [contract(kind, k, key=f"{kind}{k}") for kind in ("CE", "PE") for k in (1440.0, 1460.0, 1480.0)]
    quotes = {c.key: Quote(10, 9.9, 10.1, oi={1440.0: 100, 1460.0: 900, 1480.0: 300}[c.strike]) for c in chain}
    pin = pin_of(chain, quotes, 1452.0)
    assert pin == {"strike": 1460.0, "distance_pct": pytest.approx(0.55, abs=0.01), "oi_share": 0.69}
    assert pin_of(chain, {}, 1452.0) is None


def test_desk_reads_open_interest_around_the_money_on_expiry_day():
    today = expiry_ts("2026-12-14")
    desk = OptionDesk("sim", clock=lambda: NOW)
    plan = desk.plan("NIFTY", "bull", 25930, 25930, 25900, 26000, {"NIFTY"}, grade=None)
    assert plan["pin"] is None and today < plan["contracts"][0]["expiry_ts"]  # NIFTY's next expiry is Tuesday
    tuesday = OptionDesk("sim", clock=lambda: expiry_ts("2026-12-15") - 3 * 3600)
    on_expiry = tuesday.plan("NIFTY", "bull", 25930, 25930, 25900, 26000, {"NIFTY"})
    text = option_text({**on_expiry, "levels": {"entry": 25930, "stop": 25900, "target": 26000, "source": "test"}})
    assert on_expiry["contracts"][0]["expiry_today"] and "EXPIRY TODAY" in text
    assert "delivery" not in text  # index options settle in cash
