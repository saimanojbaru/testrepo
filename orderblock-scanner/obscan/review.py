"""The Research tab: every finished plan trade audited one by one, and the same trades cut by factor.

For research only. Nothing here goes back into an alert, a tier or the forward test, and every screen of the tab
says so (``BANNER``): a rule changed because of what shows here ends the registered test, so acting on it means
writing a new registration and starting a new test.

Per trade: the entry (the ask moments after the alert, and the spread), the exit (the bid, and why: the stop, the
2R target or the clock), the stock's R and the option's, the checks at the alert, implied volatility at the entry
and the exit, what the protocol expected (the grade's measured edge less this trade's estimated costs) against
what happened (the furthest the stock went each way, and when), and the gap between the stock's R and the
option's - the cost of trading the plan with an option - split into the stock's move priced on the option, the
spread, charges, time decay and the change in volatility (those two estimated), and what is left.

By factor (grade, stop width, alert time, volatility, spread at the entry, expiry day, side, stock, sector):
trades, the stock's mean R and the option's, standard errors clustered by day and by stock, the share that
reached the target, the same trade at the same minute on past sessions (``obscan.control``) and the difference.
Each slice gets one line: "too few trades to say" (under ``MIN_TRADES`` trades or ``MIN_DAYS`` days),
"consistent with zero" (within one standard error), or a positive or negative estimate with how far from zero
it is. With no real effect anywhere, one slice in three lands beyond one standard error and about one in twenty
beyond two, so a screen of forty slices shows a dozen "estimates" by chance alone; the tab counts them.
"""

from __future__ import annotations

import csv
import io
import math
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from .costs import instrument_cost_bps, slippage_bps
from .evaluate import two_way_se
from .evidence import EDGE_MARGIN_R
from .insights import CHECK_LABELS
from .options import monthly_expiry_today
from .protocol import IV_BUCKETS, MAX_MISSING_QUOTES
from .sectors import sector_of
from .timeutil import fmt_ist, ist_seconds_of_day

BANNER = ("This tab is for research. The forward test is running. Changes to rules that make an alert end the test. "
          "To act on what you see here, write a new registration and start a new test. "
          "See docs/forward-test-protocol.md.")
MIN_TRADES = 10
MIN_DAYS = 5
FEW_TRADES = 30
ONE_SE_CHANCE = 0.317   # share of slices with no real effect beyond one standard error (two-sided normal)
TWO_SE_CHANCE = 0.046   # and beyond two
MINUTES_PER_DAY = 1440  # Black-Scholes theta is per calendar day
TRADES_SHOWN = 100
TRADES_MAX = 500
TEXT_MAX = 3800  # a Telegram message holds 4096 characters
INF = math.inf
STOP_BUCKETS = (("0-15 bps", 0.0, 15.0), ("15-25 bps", 15.0, 25.0), ("25-35 bps", 25.0, 35.0),
                ("35-50 bps", 35.0, 50.0), ("50+ bps", 50.0, INF))
HOUR_BUCKETS = (("09:15-10:30", 9 * 60 + 15, 10 * 60 + 30), ("10:30-13:00", 10 * 60 + 30, 13 * 60),
                ("13:00-14:00", 13 * 60, 14 * 60), ("14:00-15:00", 14 * 60, 15 * 60), ("after 15:00", 15 * 60, 24 * 60))
SPREAD_BUCKETS = (("under 1%", 0.0, 1.0), ("1-2%", 1.0, 2.0), ("over 2%", 2.0, INF))
NO_QUOTE = "no quote"
FACTORS = ("grade", "stop", "hour", "iv", "spread", "expiry", "bias", "stock", "sector")
FACTOR_LABELS = {"grade": "Grade", "stop": "Stop width", "hour": "Alert time", "iv": "Implied volatility at the alert",
                 "spread": "Option spread at the entry", "expiry": "Expiry day", "bias": "Side", "stock": "Stock",
                 "sector": "Sector"}
FIXED_ORDER = {"grade": ("A", "B", "C"), "stop": tuple(b[0] for b in STOP_BUCKETS),
               "hour": tuple(b[0] for b in HOUR_BUCKETS), "iv": (*(b[0] for b in IV_BUCKETS), NO_QUOTE),
               "spread": (*(b[0] for b in SPREAD_BUCKETS), NO_QUOTE), "expiry": ("no", "yes"),
               "bias": ("long", "short")}
EXIT_REASONS = {"win": "the 2R target", "loss": "the stop", "timeout": "the clock (120 minutes or 15:25)"}
CONTROL_NOTE = ("Control: the same trade (stock, side, stop as a share of the price, 2R target, 120 minutes, out by "
                "15:25) entered at the close of the same minute on each past session the app held, as the backtest's "
                "random-entry baseline did. The difference is the zone's edge over that minute, before costs.")
VERDICT_RULE = ("Verdicts: under 10 trades or 5 days, too few to say; within 1 SE of zero, consistent with zero; "
                "otherwise a positive or negative estimate, marked 1-2 SE (where a slice with no real effect lands "
                "one time in three) or beyond 2 SE (one time in twenty). Standard errors are clustered by day and "
                "by stock.")


# ----- one trade -------------------------------------------------------------------------------------------
def stock_r(t: dict[str, Any]) -> float | None:
    o = t.get("outcome") or {}
    return None if o.get("r") is None else float(o["r"])


def option_r(t: dict[str, Any]) -> float | None:
    res = t.get("option_result") or {}
    return None if res.get("r") is None else float(res["r"])


def control_r(t: dict[str, Any]) -> float | None:
    c = t.get("control") or {}
    return None if c.get("mean_r") is None else float(c["mean_r"])


def net_r(t: dict[str, Any], instrument: str, cost_bps: float) -> float | None:
    """The trade's result after costs for the instrument: the option's own R, or the stock's R less the cost model
    (charges and a typical spread, plus a tick a fill for futures), as the forward test counts it."""
    if instrument == "options":
        return option_r(t)
    r, entry, stop = stock_r(t), t.get("entry"), t.get("stop")
    if r is None or not entry or stop is None or entry == stop:
        return None
    entry_px, stop_px = float(entry), float(stop)
    return r - (cost_bps + slippage_bps(instrument, entry_px)) / 1e4 * entry_px / abs(entry_px - stop_px)


def entry_spread_pct(t: dict[str, Any]) -> float | None:
    """The option's spread, % of the mid, at the entry quote (else at the alert's quote)."""
    q = t.get("entry_quote") or {}
    bid, ask = q.get("bid"), q.get("ask")
    if bid and ask and ask >= bid:
        return round((ask - bid) / ((ask + bid) / 2) * 100, 2)
    pct = (t.get("option") or {}).get("spread_pct")
    return None if pct is None else float(pct)


def _band(value: float | None, buckets: tuple[tuple[str, float, float], ...]) -> str:
    if value is None:
        return NO_QUOTE
    return next((name for name, lo, hi in buckets if lo <= value < hi), buckets[-1][0])


def buckets(t: dict[str, Any]) -> dict[str, str]:
    """The slice a trade falls in for each factor."""
    minute = ist_seconds_of_day(int(t["alert_ts"])) // 60
    option = t.get("option") or {}
    iv = option.get("iv")
    on_expiry = bool(option.get("expiry_today")) if option else monthly_expiry_today(int(t["alert_ts"]))
    risk = t.get("risk_bps")
    return {"grade": str(t.get("grade") or "?"),
            "stop": "?" if risk is None else _band(float(risk), STOP_BUCKETS),
            "hour": next((name for name, lo, hi in HOUR_BUCKETS if lo <= minute < hi), "before 09:15"),
            "iv": _band(None if iv is None else float(iv), IV_BUCKETS),
            "spread": _band(entry_spread_pct(t), SPREAD_BUCKETS),
            "expiry": "yes" if on_expiry else "no",
            "bias": "long" if t.get("direction") == "bull" else "short",
            "stock": str(t["symbol"]), "sector": sector_of(str(t["symbol"]))}


def option_gap(t: dict[str, Any]) -> dict[str, Any] | None:
    """Stock R less option R, and the option's R taken apart (in R of the option's risk at the alert).

    The option's 1R is its premium lost at the stop plus the spread and charges, so one R of the stock is
    1 / (1 + cost) R of the option before anything else. Then the spread paid (half at each quote) and charges
    come off, time decay (theta for the minutes held) and the volatility change (vega times the change) are
    estimates, and what is left is the curvature of the option's price, the model and quote noise."""
    s, o = stock_r(t), option_r(t)
    if s is None or o is None:
        return None
    res, opt = t.get("option_result") or {}, t.get("option") or {}
    out: dict[str, Any] = {"gap_r": round(s - o, 3), "stock_r": s, "option_r": o, "parts": None}
    risk_lot, lot = res.get("risk_lot") or opt.get("risk_lot"), res.get("lot") or opt.get("lot")
    cost = opt.get("cost_r")
    if not risk_lot or not lot or cost is None:
        return out
    risk_lot, lot = float(risk_lot), float(lot)
    stock_part = s / (1 + float(cost))
    spread = -((res.get("entry_spread") or 0.0) + (res.get("exit_spread") or 0.0)) / 2 * lot / risk_lot
    charges = -(res.get("charges") or 0.0) / risk_lot
    held = (t.get("outcome") or {}).get("held_min")
    theta = opt.get("theta_day")
    decay = None if theta is None or held is None else float(theta) * float(held) / MINUTES_PER_DAY / risk_lot
    vega, iv_in, iv_out = opt.get("vega_lot"), res.get("entry_iv"), res.get("exit_iv")
    vol = None if None in (vega, iv_in, iv_out) else float(vega) * (float(iv_out) - float(iv_in)) / risk_lot
    other = o - (stock_part + spread + charges + (decay or 0.0) + (vol or 0.0))
    out["parts"] = {"stock_move": round(stock_part, 3), "spread": round(spread, 3), "charges": round(charges, 3),
                    "time_decay": None if decay is None else round(decay, 3),
                    "iv_change": None if vol is None else round(vol, 3), "other": round(other, 3)}
    return out


def _expected(t: dict[str, Any], instrument: str) -> dict[str, Any]:
    edge, cost, net = t.get("edge_r"), (t.get("cost_r") or {}).get(instrument), (t.get("net_r") or {}).get(instrument)
    parts = [f"grade {t.get('grade')}: {edge:+.2f}R before costs (measured)" if edge is not None
             else f"grade {t.get('grade')}: no measured edge"]
    if cost is not None and net is not None:
        parts.append(f"{instrument} costs {cost:.2f}R here (est.), so {net:+.2f}R expected after costs (est.)")
    else:
        parts.append(f"{instrument} costs not priced at the alert")
    stop, target = t.get("stop"), t.get("target")
    if stop is not None and target is not None:
        parts.append(f"stop {stop:,.2f}, 2R target {target:,.2f}")
    return {"edge_r": edge, "cost_r": cost, "net_r": net, "text": "; ".join(parts) + "."}


def _happened(t: dict[str, Any]) -> dict[str, Any]:
    o = t.get("outcome")
    if o is None:
        return {"text": "Not followed to the end: the app was not running for all of it."}
    r, held, best, worst = o.get("r"), o.get("held_min"), o.get("mfe_r"), o.get("mae_r")
    when = "" if held is None else f" ({held} min in)"
    exit_at = fmt_ist(int(o["exit_ts"]))
    best_at = f" at {fmt_ist(int(o['mfe_ts']))}" if o.get("mfe_ts") else ""
    if r is None:
        text = f"Closed on time at {exit_at} without a price."
    elif o.get("outcome") == "win":
        text = f"Reached the 2R target at {exit_at}{when}" + (f"; worst on the way {worst:+.2f}R." if worst is not None
                                                             else ".")
    elif o.get("outcome") == "loss":
        text = f"Stopped at {exit_at}{when}" + (f"; best before that {best:+.2f}R{best_at}." if best is not None
                                                else ".")
    elif best is not None:
        faded = "then faded" if best - r >= 0.5 else "and held near it"
        text = (f"Best {best:+.2f}R{best_at}, {faded}; worst {worst:+.2f}R; out on time at {exit_at} "
                f"at {r:+.2f}R{when}.")
    else:
        text = f"Out on time at {exit_at} at {r:+.2f}R{when}."
    return {"mfe_r": best, "mae_r": worst, "mfe_ts": o.get("mfe_ts"), "held_min": held, "text": text}


def _first(*values: Any) -> Any:
    return next((v for v in values if v is not None), None)


def trade_view(t: dict[str, Any], instrument: str = "options") -> dict[str, Any]:
    """Everything the per-trade audit shows, for one trade."""
    o, res, opt, q = (t.get("outcome") or {}), (t.get("option_result") or {}), (t.get("option") or {}), \
        (t.get("entry_quote") or {})
    s, op, ctrl = stock_r(t), option_r(t), control_r(t)
    lot, risk_lot = res.get("lot") or opt.get("lot"), res.get("risk_lot") or opt.get("risk_lot")
    entry_spread, exit_spread = _first(res.get("entry_spread"), q.get("spread")), res.get("exit_spread")
    entry_iv = _first(res.get("entry_iv"), q.get("iv"))
    spread_rupees = None if lot is None or entry_spread is None or exit_spread is None \
        else round((entry_spread + exit_spread) / 2 * lot, 2)
    entry_at = res.get("entry_at") or q.get("at")
    return {
        "id": f"{t['symbol']}@{t['alert_ts']}", "symbol": t["symbol"], "day": t["day"],
        "time": fmt_ist(int(t["alert_ts"])), "grade": t.get("grade"), "tier": t.get("tier"),
        "direction": t.get("direction"), "side": {"bull": "CE", "bear": "PE"}.get(t.get("direction") or ""),
        "plan": {"entry": t.get("entry"), "stop": t.get("stop"), "target": t.get("target"),
                 "risk_bps": t.get("risk_bps")},
        "checks": t.get("checks") or {}, "contract": opt.get("label"),
        "entry": {"time": fmt_ist(int(entry_at)) if entry_at else None,
                  "ask": _first(res.get("entry_ask"), q.get("ask")),
                  "spread": entry_spread, "spread_pct": entry_spread_pct(t), "iv": entry_iv},
        "exit": {"time": fmt_ist(int(o["exit_ts"])) if o.get("exit_ts") else None, "bid": res.get("exit_bid"),
                 "spread": exit_spread, "reason": EXIT_REASONS.get(str(o.get("outcome"))), "iv": res.get("exit_iv")},
        "outcome": o.get("outcome"), "stock_r": s, "option_r": op, "option_error": res.get("error"),
        "iv": {"alert": opt.get("iv"), "entry": entry_iv, "exit": res.get("exit_iv")},
        "paid": {"spread_rupees": spread_rupees, "charges": res.get("charges"),
                 "spread_r": None if spread_rupees is None or not risk_lot else round(spread_rupees / risk_lot, 3),
                 "charges_r": None if res.get("charges") is None or not risk_lot
                 else round(res["charges"] / risk_lot, 3)},
        "expected": _expected(t, instrument), "happened": _happened(t), "gap": option_gap(t),
        "control": None if t.get("control") is None else {**t["control"], "edge_r": None if s is None or ctrl is None
                                                           else round(s - ctrl, 3)},
        "buckets": buckets(t), "events": t.get("events") or [],
    }


# ----- slices ----------------------------------------------------------------------------------------------
def stats(values: list[float], days: list[str], stocks: list[str]) -> dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"n": 0, "days": 0, "mean": None, "se": None}
    return {"n": n, "days": len(set(days)), "mean": round(sum(values) / n, 4),
            "se": round(two_way_se(values, days, stocks), 4) if n >= 2 else None}


def verdict(s: dict[str, Any]) -> str:
    """One line for a slice's mean: too few to say, consistent with zero, or an estimate and how far out."""
    if s["n"] < MIN_TRADES or s["days"] < MIN_DAYS or s["mean"] is None or not s["se"]:
        return "too few trades to say"
    z = s["mean"] / s["se"]
    if abs(z) <= 1:
        return "consistent with zero"
    word = "positive" if s["mean"] > 0 else "negative"
    if abs(z) <= 2:
        return f"{word} estimate, 1-2 SE (one slice in three with no real effect gets this far)"
    return f"{word} estimate, beyond 2 SE" + ("" if s["n"] >= FEW_TRADES else " (under 30 trades)")


def _of(trades: list[dict[str, Any]], value: Any) -> dict[str, Any]:
    picked = [(v, t["day"], str(t["symbol"])) for t in trades if (v := value(t)) is not None]
    return stats([p[0] for p in picked], [p[1] for p in picked], [p[2] for p in picked])


def slice_stats(trades: list[dict[str, Any]], instrument: str = "options", cost_bps: float = 0.0) -> dict[str, Any]:
    """Finished trades of one slice: stock R (every trade, intent to treat), option R (the priced ones), the
    instrument's result after costs, target hits, the control and the edge over it."""
    done = [t for t in trades if stock_r(t) is not None]
    stock = _of(done, stock_r)
    option = _of(done, option_r)
    net = _of(done, lambda t: net_r(t, instrument, cost_bps))
    control = _of(done, control_r)
    edge = _of(done, lambda t: None if control_r(t) is None else stock_r(t) - control_r(t))  # type: ignore[operator]
    n = stock["n"]
    coverage = None if n == 0 else round(option["n"] / n, 3)
    hit = None if n == 0 else round(sum(1 for t in done if (t.get("outcome") or {}).get("outcome") == "win") / n, 3)
    note = None
    if instrument == "options" and coverage is not None and coverage < 1 - MAX_MISSING_QUOTES:
        note = (f"{1 - coverage:.0%} of these trades had no option quote: the option mean leans toward calmer "
                "markets; the stock mean covers them all (intent to treat).")
    return {"n": n, "days": stock["days"], "stock": stock, "option": option, "net": net, "control": control,
            "edge": edge, "hit": hit, "coverage": coverage, "note": note, "verdict": verdict(net),
            "edge_verdict": verdict(edge)}


def slices(trades: list[dict[str, Any]], factor: str, instrument: str = "options",
           cost_bps: float = 0.0) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in trades:
        groups[buckets(t)[factor]].append(t)
    rows = [{"key": key, **slice_stats(members, instrument, cost_bps)} for key, members in groups.items()]
    order = FIXED_ORDER.get(factor)
    if order is not None:
        rows.sort(key=lambda r: order.index(r["key"]) if r["key"] in order else len(order))
    else:
        rows.sort(key=lambda r: (-r["n"], r["key"]))
    return rows


def chance(factors: list[dict[str, Any]]) -> dict[str, Any]:
    """How many slice verdicts to expect by chance alone, with no real effect anywhere."""
    judged = sum(1 for f in factors for s in f["slices"] if s["verdict"] != "too few trades to say")
    one, two = judged * ONE_SE_CHANCE, judged * TWO_SE_CHANCE
    text = (f"{judged} slice(s) have enough trades for a verdict. With no real effect anywhere, about {one:.0f} of "
            f"them would read positive or negative beyond 1 SE, and {two:.1f} beyond 2 SE, by chance alone."
            if judged else "No slice has enough trades for a verdict yet.")
    return {"judged": judged, "beyond_1se": round(one, 1), "beyond_2se": round(two, 1), "text": text}


def review_payload(trades: Iterable[dict[str, Any]], instrument: str = "options", trade_value: float = 500_000.0,
                   practice: bool = False, limit: int | None = TRADES_SHOWN) -> dict[str, Any]:
    """The whole tab: the banner, the overall line, every factor's slices and the latest trades (``limit`` of
    them, newest first; None for every one, as the export takes them)."""
    every = list(trades)
    mine = sorted((t for t in every if bool(t.get("practice")) == practice), key=lambda t: t["alert_ts"])
    done = [t for t in mine if stock_r(t) is not None]
    cost_bps = instrument_cost_bps(instrument, trade_value)
    factors = [{"key": f, "label": FACTOR_LABELS[f], "slices": slices(done, f, instrument, cost_bps)}
               for f in FACTORS]
    shown = len(done) if limit is None else max(1, min(int(limit), TRADES_MAX))
    return {"type": "review", "banner": BANNER, "instrument": instrument, "practice": practice,
            "other_kind": len(every) - len(mine), "trades_total": len(mine), "finished": len(done),
            "unfinished": len(mine) - len(done), "first_day": done[0]["day"] if done else None,
            "last_day": done[-1]["day"] if done else None, "overall": slice_stats(done, instrument, cost_bps),
            "factors": factors, "chance": chance(factors), "margin_r": EDGE_MARGIN_R,
            "trades": [trade_view(t, instrument) for t in reversed(done[-shown:])] if shown else [],
            "verdict_rule": VERDICT_RULE, "control_note": CONTROL_NOTE,
            "min_trades": MIN_TRADES, "min_days": MIN_DAYS, "check_labels": CHECK_LABELS,
            "exit_reasons": EXIT_REASONS}


# ----- export ----------------------------------------------------------------------------------------------
def _cell(v: Any) -> Any:
    """Spreadsheet-safe: text that a spreadsheet would read as a formula is quoted."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") and not _number(v):
        return "'" + v
    return "" if v is None else v


def _number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def _csv(header: list[str], rows: Iterable[list[Any]]) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(header)
    for row in rows:
        w.writerow([_cell(v) for v in row])
    return out.getvalue()


TRADE_COLUMNS = ["day", "time", "symbol", "grade", "tier", "side", "entry", "stop", "target", "risk_bps", "outcome",
                 "stock_r", "option_r", "option_error", "contract", "entry_time", "entry_ask", "entry_spread",
                 "entry_spread_pct", "exit_time", "exit_bid", "exit_spread", "charges", "iv_alert", "iv_entry",
                 "iv_exit", "mfe_r", "mae_r", "held_min", "control_n", "control_mean_r", "edge_vs_control_r",
                 "gap_r", "check_time", "check_tf_low", "check_vwap", "check_room", "check_fresh",
                 *(f"bucket_{f}" for f in FACTORS)]


def _check(v: Any) -> Any:
    return "" if v is None else int(bool(v))


def trades_csv(review: dict[str, Any]) -> str:
    rows = []
    for v in review["trades"]:
        c, g, b, h = v["control"] or {}, v["gap"] or {}, v["buckets"], v["happened"]
        rows.append([v["day"], v["time"], v["symbol"], v["grade"], v["tier"], v["side"], v["plan"]["entry"],
                     v["plan"]["stop"], v["plan"]["target"], v["plan"]["risk_bps"], v["outcome"], v["stock_r"],
                     v["option_r"], v["option_error"], v["contract"], v["entry"]["time"], v["entry"]["ask"],
                     v["entry"]["spread"], v["entry"]["spread_pct"], v["exit"]["time"], v["exit"]["bid"],
                     v["exit"]["spread"], v["paid"]["charges"], v["iv"]["alert"], v["iv"]["entry"], v["iv"]["exit"],
                     h.get("mfe_r"), h.get("mae_r"), h.get("held_min"), c.get("n"), c.get("mean_r"), c.get("edge_r"),
                     g.get("gap_r"), *(_check(v["checks"].get(k)) for k in ("time", "tf_low", "vwap", "room", "fresh")),
                     *(b[f] for f in FACTORS)])
    return _csv(TRADE_COLUMNS, rows)


SLICE_COLUMNS = ["factor", "slice", "n", "days", "stock_mean_r", "stock_se", "hit_rate", "option_n", "option_mean_r",
                 "option_se", "option_coverage", "net_mean_r", "net_se", "control_n", "control_mean_r", "edge_mean_r",
                 "edge_se", "verdict", "edge_verdict"]


def slices_csv(review: dict[str, Any]) -> str:
    rows = []
    for f in review["factors"]:
        for s in f["slices"]:
            rows.append([f["key"], s["key"], s["n"], s["days"], s["stock"]["mean"], s["stock"]["se"], s["hit"],
                         s["option"]["n"], s["option"]["mean"], s["option"]["se"], s["coverage"], s["net"]["mean"],
                         s["net"]["se"], s["control"]["n"], s["control"]["mean"], s["edge"]["mean"], s["edge"]["se"],
                         s["verdict"], s["edge_verdict"]])
    return _csv(SLICE_COLUMNS, rows)


def export(review: dict[str, Any], what: str, day: str) -> dict[str, str]:
    if what not in ("trades", "slices"):
        raise ValueError("what must be trades or slices")
    body = trades_csv(review) if what == "trades" else slices_csv(review)
    return {"filename": f"obscan-research-{what}-{day}.csv", "mime": "text/csv", "csv": body}


# ----- text (Telegram) -------------------------------------------------------------------------------------
def _mean(s: dict[str, Any]) -> str:
    if s["mean"] is None:
        return "—"
    return f"{s['mean']:+.2f}R" + ("" if s["se"] is None else f" ±{s['se']:.2f}")


def review_text(review: dict[str, Any], recent: int = 5, max_chars: int = TEXT_MAX) -> str:
    """The tab for a chat: the banner, the grade slices, the chance line, then as many of the latest trades as
    fit in ``max_chars``."""
    lines = [review["banner"], ""]
    if not review["finished"]:
        lines.append("No finished plan trade yet. Each plan alert is followed to its stop, its 2R target or the "
                     "clock, and lands here.")
        return "\n".join(lines)
    kind = "practice" if review["practice"] else "real"
    lines.append(f"{review['finished']} finished {kind} plan trade(s), {review['first_day']} to {review['last_day']}"
                 + (f"; {review['unfinished']} not finished" if review["unfinished"] else "") + ".")
    for s in next(f for f in review["factors"] if f["key"] == "grade")["slices"]:
        option = f"; option {_mean(s['option'])} ({s['coverage']:.0%} priced)" if s["option"]["n"] else ""
        control = f"; vs control {_mean(s['edge'])}" if s["edge"]["n"] else ""
        lines.append(f"Grade {s['key']}: n={s['n']}, stock {_mean(s['stock'])}{option}{control}, "
                     f"target hit {s['hit']:.0%} - {s['verdict']}.")
    lines.append(review["chance"]["text"])
    lines.append("")
    lines.append("Latest:")
    used = sum(len(x) + 1 for x in lines)
    for v in review["trades"][:recent]:
        option = "" if v["option_r"] is None else f", option {v['option_r']:+.2f}R"
        stock = "open" if v["stock_r"] is None else f"{v['stock_r']:+.2f}R"
        line = f"{v['day']} {v['time']} {v['symbol']} {v['grade']}: {stock}{option}. {v['happened']['text']}"
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)
