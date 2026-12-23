"""The Board: today's setups as research rows, each with the option a plan would use and a fixed timeframe.

Read-only. It lays out what the live path already decided - each touch alert's tier, the plan tracker's open
plans and results, the option watch's cached quote - and nothing an alert, a tier or the forward test reads
comes from here. Four classes:

* Actionable (est.) - a grade-A touch alert whose tier is critical, inside its entry window (until one minute
  after the 1-minute bar that touched closed), and not on its contract's expiry day. The tier is the alert's
  own, from ``priority.Classifier``: an after-costs estimate above the margin, a contract that is not thin,
  volatility under the ceiling, before 15:00. The only class that can be critical.
* Watch - grade A approaching the zone (within ``insights.NEAR_PCT``) or in it before a bar has closed there,
  or a grade-A touch whose tier is not critical, or any grade-A touch on an expiry day. The row says why: the
  after-costs line in the card's words, a thin contract, volatility, after 15:00, the expiry day, no quote.
* Context only - grade B or C in or near the zone, and every index, as levels only.
* Expired - a touch whose entry window has closed, or anything once 15:25 has passed: the trade the protocol
  took, as the journal follows it.

The timeframe is the forward test's: enter by one minute after the touch; exit at the stop, at the 2R target,
or 120 minutes after the touch or at 15:25, whichever comes first (``journal.PlanTracker``). No row tells
anyone to trade: its words are Enter by, Exit by, Watch and Expired.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .config import NSE_CLOSE_MIN
from .costs import after_costs, stop_bps
from .evaluate import EvalConfig
from .evidence import EDGE_MARGIN_R, FITNESS_BADGE, PLAN_RR
from .indices import INDEX_SYMBOLS
from .insights import CHECK_LABELS, Setup
from .linkage import impact_text, plan_impact
from .models import Direction, Zone
from .options import DELIVERY_NOTE, monthly_expiry_today
from .priority import Classifier
from .sectors import is_index
from .timeutil import fmt_ist, ist_day, session_close_ts, session_open_ts

ENTRY_WINDOW_SEC = 60
CLASSES = ("actionable", "watch", "context", "expired")
CLASS_LABELS = {"actionable": "Actionable (est.)", "watch": "Watch", "context": "Context only", "expired": "Expired"}
FOOTER = "Not a tested signal. Paper only. See evidence screen."
NO_QUOTE = "Option contract unavailable — no quote"
INDEX_LABEL = "Description of positioning, not support/resistance"
INDEX_WHY = ("On all six indices zone trades did 0.06R a trade worse than random ones, and option walls broke as "
             "often as any level that far away: where orders sat, not where the price has to turn.")
VERDICTS = {"negative": "Negative after costs (est.)", "no_edge": "No clear edge after costs (est.)",
            "covers": "Covers costs here (est., unproven)"}
INSTRUMENT_NAMES = {"options": "Options", "futures": "Futures", "cash": "Cash"}
EXPIRY_CAP = "Expiry day: capped at Watch"
BOARD_NOTE = ("Research rows, not trade calls. Each stock setup is shown with the option a plan would use and the "
              "forward test's clock: enter by one minute after the bar that touched closes, exit at the stop, the "
              "2R target, 120 minutes or 15:25. Only Actionable (est.) can be a critical alert.")
WATCH_STATES = ("in_zone", "approaching")
TEXT_MAX = 3800  # a Telegram message holds 4096 characters
MORE_RESERVE = 40  # room for the "... N more" line
OPTION_VIEW = ("label", "kind", "strike", "expiry", "expiry_today", "lot", "bid", "ask", "mid", "spread_pct", "iv",
               "delta", "gamma_1pct", "theta_day", "vega_lot", "risk_lot", "cost_r", "liquidity", "liquidity_why",
               "moneyness", "practice", "at_entry", "at_stop", "at_target")
_EVAL = EvalConfig()
_GRADE_RANK = {"A": 0, "B": 1, "C": 2}


@dataclass(frozen=True)
class BoardInputs:
    now: int
    setups: Mapping[str, Setup]
    trades: Sequence[dict[str, Any]]                   # today's plan trades (``tradelog.DayLog.trades``)
    open_keys: frozenset[tuple[str, int]] = frozenset()  # (stock, alert time) of plans the tracker still follows
    quotes: Mapping[str, dict[str, Any]] | None = None  # stock -> fresh option summary for its setup's side
    instrument: str = "options"
    trade_value: float = 500_000.0
    open_min: int = 9 * 60 + 15
    close_min: int = 15 * 60 + 30
    practice: bool = False


# ----- the fixed timeframe ---------------------------------------------------------------------------------
def enter_by(touch_ts: int) -> int:
    """The end of the entry window: one minute after the bar that touched closed (the alert's time)."""
    return touch_ts + ENTRY_WINDOW_SEC


def square_off(ts: int, close_min: int) -> int:
    return session_close_ts(ts, close_min) - _EVAL.exit_before_close_min * 60


def exit_by(touch_ts: int, close_min: int) -> int:
    """The forward test's latest exit: 120 minutes after the touch or 15:25, whichever is first."""
    return min(touch_ts + _EVAL.max_hold_min * 60, square_off(touch_ts, close_min))


# ----- the classes -----------------------------------------------------------------------------------------
def cost_verdict(net_r: float | None, instrument: str = "options", margin_r: float = EDGE_MARGIN_R) -> dict[str, str]:
    """The card's after-costs badge, in its three states (``card.js``): negative when the estimate rounds below
    zero, no clear edge up to the margin, covers costs above it."""
    if net_r is None:
        name = INSTRUMENT_NAMES.get(instrument, instrument)
        return {"state": "unpriced", "text": f"{name} not priced" + (": no quote" if instrument == "options" else "")}
    if math.floor(net_r * 100 + 0.5) < 0:  # JavaScript's Math.round, as the card rounds
        return {"state": "negative", "text": VERDICTS["negative"]}
    if net_r <= margin_r:
        return {"state": "no_edge", "text": VERDICTS["no_edge"]}
    return {"state": "covers", "text": VERDICTS["covers"]}


def touch_class(grade: str | None, tier: str | None, now: int, touch_ts: int, close_min: int,
                expiry_day: bool) -> str:
    if now > enter_by(touch_ts) or now >= square_off(touch_ts, close_min):
        return "expired"
    if grade != "A":
        return "context"
    return "actionable" if tier == "critical" and not expiry_day else "watch"


def setup_class(grade: str | None) -> str:
    return "watch" if grade == "A" else "context"


def tier_if_touched(instrument: str, symbol: str, ts: int, grade: str, option: dict[str, Any] | None,
                    costs: dict[str, Any] | None, close_min: int = NSE_CLOSE_MIN) -> tuple[str, str]:
    """The tier a touch at ``ts`` would get, from the classifier itself (a fresh one: nothing is remembered)."""
    tagged = Classifier(instrument, close_min).tag({"kind": "zone_touched", "symbol": symbol, "ts": ts, "plan": "board",
                                         "grade": grade, "option": option, "costs": costs})
    return str(tagged["tier"]), str(tagged["why"])


def expiry_day(option: dict[str, Any] | None, ts: int) -> bool:
    """The contract's own flag, or the calendar's monthly expiry when there is no quote."""
    return bool(option.get("expiry_today")) if option else monthly_expiry_today(ts)


def option_view(option: dict[str, Any] | None) -> dict[str, Any] | None:
    if not option:
        return None
    out = {k: option.get(k) for k in OPTION_VIEW}
    bid, ask = option.get("bid"), option.get("ask")
    if out["mid"] is None and bid and ask and ask >= bid:
        out["mid"] = round((bid + ask) / 2, 2)
    return out


# ----- rows ------------------------------------------------------------------------------------------------
def _side(direction: str | None) -> str | None:
    return {"bull": "CE", "bear": "PE"}.get(direction or "")


def _plan(entry: float | None, stop: float | None, target: float | None, risk_bps: float | None) -> dict[str, Any]:
    if risk_bps is None and entry and stop is not None:
        risk_bps = round(stop_bps(entry, stop), 1)
    return {"entry": entry, "stop": stop, "target": target, "rr": PLAN_RR, "risk_bps": risk_bps}


def _drift_r(direction: str | None, entry: float | None, stop: float | None, price: float | None) -> float | None:
    if entry is None or stop is None or price is None or entry == stop:
        return None
    sign = 1 if direction == "bull" else -1
    return round((price - entry) * sign / abs(entry - stop), 2)


def _costs(net_r: dict[str, Any] | None, cost_r: dict[str, Any] | None, edge_r: float | None,
           instrument: str) -> dict[str, Any]:
    return {"instrument": instrument, "net_r": (net_r or {}).get(instrument), "cost_r": (cost_r or {}).get(instrument),
            "edge_r": edge_r, "margin_r": EDGE_MARGIN_R}


def _exit_text(ts: int, close_min: int, hypothetical: bool = False) -> str:
    last = exit_by(ts, close_min)
    why = "15:25 square-off" if last == square_off(ts, close_min) else f"{_EVAL.max_hold_min} min max hold"
    head = "If touched now: exit by" if hypothetical else "Exit by"
    return f"{head} {fmt_ist(last)} ({why}), or at the stop or the 2R target"


def result_view(t: dict[str, Any], open_keys: frozenset[tuple[str, int]], close_min: int) -> dict[str, Any]:
    """What the protocol's trade did: still open, closed (stock and option result), or not followed."""
    o = t.get("outcome")
    res = t.get("option_result") or {}
    if o is None:
        if (t["symbol"], t["alert_ts"]) in open_keys:
            return {"status": "open",
                    "text": f"Protocol trade open: exit by {fmt_ist(exit_by(t['alert_ts'], close_min))} at the latest"}
        return {"status": "not_followed", "text": "Not followed: the app was not running for all of it"}
    how = {"win": "at the 2R target", "loss": "at the stop", "timeout": "on time"}.get(str(o.get("outcome")), "")
    r = o.get("r")
    text = f"Closed {fmt_ist(int(o['exit_ts']))} {how}".rstrip()
    text += f": {r:+.2f}R on the stock" if r is not None else ": no price at the exit"
    if res.get("r") is not None:
        text += f"; option {float(res['r']):+.2f}R at the quotes"
    elif res.get("error"):
        text += f"; option: {res['error']}"
    return {"status": "closed", "outcome": o.get("outcome"), "r": r, "exit_ts": o.get("exit_ts"),
            "option_r": res.get("r"), "option_error": res.get("error"), "text": text}


def touch_row(t: dict[str, Any], inp: BoardInputs) -> dict[str, Any]:
    """A plan alert of today: in its entry window, or expired with the protocol's trade."""
    ts, grade, option = int(t["alert_ts"]), t.get("grade"), t.get("option")
    on_expiry = expiry_day(option, ts)
    cls = touch_class(grade, t.get("tier"), inp.now, ts, inp.close_min, on_expiry)
    costs = _costs(t.get("net_r"), t.get("cost_r"), t.get("edge_r"), inp.instrument)
    setup = inp.setups.get(t["symbol"])
    price = setup.price if setup is not None else None
    impact = t.get("impact") or []
    caps = [EXPIRY_CAP] if on_expiry and grade == "A" and t.get("tier") == "critical" else []
    window = {"detected": ts, "enter_by": enter_by(ts), "exit_by": exit_by(ts, inp.close_min),
              # never more than the window: a clock a moment behind the bar's close must not lengthen it
              "seconds_left": min(ENTRY_WINDOW_SEC, max(0, enter_by(ts) - inp.now)) if cls != "expired" else 0,
              "detected_text": f"Detected {fmt_ist(ts)} (bar close). Grade {grade or '?'}.",
              "enter_text": f"Enter by {fmt_ist(enter_by(ts))} (1 min after touch)",
              "exit_text": _exit_text(ts, inp.close_min)}
    return {"id": f"{t['symbol']}@{ts}", "symbol": t["symbol"], "class": cls, "label": CLASS_LABELS[cls],
            "source": "touch", "state": "touched", "grade": grade, "direction": t.get("direction"),
            "side": _side(t.get("direction")), "price": price, "distance_pct": 0.0,
            "drift_r": _drift_r(t.get("direction"), t.get("entry"), t.get("stop"), price),
            "plan": _plan(t.get("entry"), t.get("stop"), t.get("target"), t.get("risk_bps")),
            "option": option_view(option), "option_note": None if option else NO_QUOTE, "costs": costs,
            "verdict": cost_verdict(costs["net_r"], inp.instrument), "tier": t.get("tier"), "why": t.get("why"),
            "tier_basis": "the alert's tier", "caps": caps, "warning": DELIVERY_NOTE if on_expiry else None,
            "time": window, "checks": t.get("checks") or {}, "impact": impact, "impact_text": impact_text(impact),
            "events": t.get("events") or [], "result": result_view(t, inp.open_keys, inp.close_min)}


def setup_row(s: Setup, inp: BoardInputs) -> dict[str, Any]:
    """A stock in or near its plan's zone that has not touched it yet today."""
    assert s.zone is not None and s.entry is not None and s.stop is not None
    direction = s.zone.direction.value
    option = (inp.quotes or {}).get(s.symbol)
    costs_full = after_costs(s.grade, s.entry, s.stop, inp.trade_value, option)
    rows = costs_full["rows"]
    costs = _costs({k: v["net_r"] for k, v in rows.items()}, {k: v["cost_r"] for k, v in rows.items()},
                   costs_full["edge_r"], inp.instrument)
    next_close = inp.now - inp.now % 60 + 60  # a touch is seen when this minute's bar closes
    tier = why = None
    if s.grade == "A":
        tier, why = tier_if_touched(inp.instrument, s.symbol, next_close, s.grade, option, costs_full,
                                   inp.close_min)
    on_expiry = expiry_day(option, inp.now)
    impact = plan_impact(s.symbol, s.entry, s.stop, s.target)
    where = ("Inside the zone: a touch is confirmed when a 1-minute bar closes in it" if s.state == "in_zone"
             else f"Approaching: {s.distance_pct or 0:.2f}% from the zone")
    window = {"detected": None, "enter_by": None, "exit_by": exit_by(next_close, inp.close_min), "seconds_left": None,
              "detected_text": f"{where}. Grade {s.grade}.",
              "enter_text": "Enter by: 1 min after a bar closes in the zone",
              "exit_text": _exit_text(next_close, inp.close_min, hypothetical=True)}
    cls = setup_class(s.grade)
    return {"id": f"{s.symbol}@{s.zone.id}", "symbol": s.symbol, "class": cls, "label": CLASS_LABELS[cls],
            "source": "setup", "state": s.state, "grade": s.grade, "direction": direction, "side": _side(direction),
            "price": s.price, "distance_pct": round(s.distance_pct or 0.0, 2), "drift_r": None,
            "plan": _plan(s.entry, s.stop, s.target, None), "option": option_view(option),
            "option_note": None if option else NO_QUOTE, "costs": costs,
            "verdict": cost_verdict(costs["net_r"], inp.instrument), "tier": tier, "why": why,
            "tier_basis": "if a bar closed in the zone now", "caps": [],
            "warning": DELIVERY_NOTE if on_expiry else None,
            "time": window, "checks": {c.key: c.ok for c in s.checks}, "impact": impact,
            "impact_text": impact_text(impact), "events": [], "result": None}


def _level(z: Zone | None, price: float) -> dict[str, Any] | None:
    if z is None:
        return None
    return {"low": z.bottom, "high": z.top, "tf": z.tf, "kind": "demand" if z.direction is Direction.BULL else "supply",
            "distance_pct": round(z.distance_pct(price), 2), "inside": z.bottom <= price <= z.top}


def index_row(s: Setup) -> dict[str, Any]:
    """An index: direction and the nearest zones either side, never a contract or a plan."""
    price = s.price or 0.0
    contested = s.support is not None and s.resistance is not None and s.support.top > s.resistance.bottom
    return {"id": f"{s.symbol}@index", "symbol": s.symbol, "class": "context", "label": CLASS_LABELS["context"],
            "source": "index", "state": "index", "grade": None, "direction": None, "side": None, "price": s.price,
            "bias": {"bull": "Up", "bear": "Down"}.get(s.bias, "Mixed"), "reasons": list(s.reasons),
            "levels": {"below": _level(s.support, price), "above": _level(s.resistance, price), "contested": contested},
            "level_label": INDEX_LABEL, "note": INDEX_WHY}


def _rank(row: dict[str, Any]) -> tuple[Any, ...]:
    cls = CLASSES.index(row["class"])
    if row["source"] == "touch":
        when = row["time"]["detected"]
        return (cls, 0, -when if row["class"] == "expired" else when, row["symbol"])
    if row["source"] == "setup":
        return (cls, 1, row["state"] != "in_zone", _GRADE_RANK.get(row["grade"], 3), row["distance_pct"],
                row["symbol"])
    order = INDEX_SYMBOLS.index(row["symbol"]) if row["symbol"] in INDEX_SYMBOLS else len(INDEX_SYMBOLS)
    return (cls, 2, order, 0, 0.0, row["symbol"])


def session_state(now: int, open_min: int, close_min: int) -> str:
    if now < session_open_ts(now, open_min):
        return "pre-open"
    if now >= session_close_ts(now, close_min):
        return "closed"
    return "after 15:25" if now >= square_off(now, close_min) else "open"


def build_board(inp: BoardInputs) -> dict[str, Any]:
    """Every row of the board, ranked: Actionable, Watch, Context, then Expired (newest first)."""
    day = ist_day(inp.now)
    trades = [t for t in inp.trades if ist_day(int(t["alert_ts"])) == day
              and bool(t.get("practice")) == inp.practice]
    touched = {(t["symbol"], t.get("zone_id")) for t in trades}
    rows = [touch_row(t, inp) for t in trades]
    state = session_state(inp.now, inp.open_min, inp.close_min)
    for symbol, s in inp.setups.items():
        if s.state == "index":
            rows.append(index_row(s))
        elif (state == "open" and not is_index(symbol) and s.state in WATCH_STATES and s.zone is not None
              and s.entry is not None and s.stop is not None and (symbol, s.zone.id) not in touched):
            rows.append(setup_row(s, inp))
    rows.sort(key=_rank)
    return {"type": "board", "ts": inp.now, "time": fmt_ist(inp.now), "session": state, "rows": rows,
            "counts": {c: sum(1 for r in rows if r["class"] == c) for c in CLASSES}, "labels": CLASS_LABELS,
            "instrument": inp.instrument, "margin_r": EDGE_MARGIN_R, "practice": inp.practice,
            "window_sec": ENTRY_WINDOW_SEC, "max_hold_min": _EVAL.max_hold_min, "badge": FITNESS_BADGE,
            "footer": FOOTER, "note": BOARD_NOTE, "index_label": INDEX_LABEL, "index_note": INDEX_WHY,
            "no_quote": NO_QUOTE, "check_labels": CHECK_LABELS}


# ----- text (Telegram) -------------------------------------------------------------------------------------
def _contract(row: dict[str, Any]) -> str:
    o = row.get("option")
    if not o:
        return f"{row['side']} · {NO_QUOTE}"
    expiry = f"{o['expiry']}{' (EXPIRY TODAY)' if o.get('expiry_today') else ''}"
    return f"{o['kind']} {o['strike']:g} · {expiry}"


def _option_line(o: dict[str, Any]) -> str:
    def num(key: str, fmt: str) -> str:
        return "—" if o.get(key) is None else format(o[key], fmt)
    line = (f"Option (est.): ask {num('ask', '.2f')}, mid {num('mid', '.2f')}, IV {num('iv', '.0f')}%, "
            f"spread {num('spread_pct', '.1f')}%, delta {num('delta', '+.2f')}, risk at stop "
            f"₹{num('risk_lot', ',.0f')}/lot")
    if o.get("at_entry") is None:
        return line
    return (f"{line}\n  Plan (option, est., today's IV): entry {num('at_entry', '.2f')}, "
            f"stop {num('at_stop', '.2f')}, 2R {num('at_target', '.2f')}")


def _px(v: float | None) -> str:
    return "—" if v is None else f"{v:,.2f}"


def row_text(row: dict[str, Any]) -> list[str]:
    if row["source"] == "index":
        lv = row["levels"]
        parts = [f"{row['symbol']}: {row['bias']}"]
        for side, word in (("below", "below"), ("above", "above")):
            z = lv[side]
            if z:
                where = "inside" if z["inside"] else f"{z['distance_pct']:.2f}% {word}"
                parts.append(f"{z['kind']} {z['low']:,.2f}–{z['high']:,.2f} ({where})")
        return [" · ".join(parts) + f". {INDEX_LABEL}."]
    head = f"[{row['label']}] {row['symbol']} {_contract(row)} · grade {row['grade']}"
    lines = [head]
    if row["class"] == "expired":
        lines.append(f"  {row['verdict']['text']} · {row['time']['detected_text']} {row['result']['text']}.")
        return lines
    p = row["plan"]
    lines.append(f"  {row['verdict']['text']} · {row['time']['enter_text']} · {row['time']['exit_text']}")
    lines.append(f"  Plan (stock): entry {_px(p['entry'])}, stop {_px(p['stop'])}, 2R {_px(p['target'])}, "
                 f"risk {p['risk_bps'] or 0:.0f} bps")
    if row.get("option"):
        lines.append("  " + _option_line(row["option"]))
    if row["class"] == "watch" and row.get("why"):
        lines.append(f"  Why not Actionable: {row['why']}")
    for cap in row.get("caps") or []:
        lines.append(f"  {cap}")
    if row.get("warning"):
        lines.append(f"  {row['warning']}")
    return lines


def _size(lines: list[str]) -> int:
    return sum(len(x) + 1 for x in lines)


def board_text(board: dict[str, Any], limit: int = 8, max_chars: int = TEXT_MAX) -> str:
    """The board for a chat: whole rows only, as many as fit in ``max_chars`` with the footer, which is never cut."""
    rows = board["rows"]
    if not rows:
        return f"Board {board['time']}: nothing in or near a zone. {board['footer']}"
    counts = board["counts"]
    head = [f"Board {board['time']} · {board['badge']}", " · ".join(f"{CLASS_LABELS[c]} {counts[c]}" for c in CLASSES)]
    body: list[str] = []
    used = _size(head) + len(board["footer"]) + MORE_RESERVE
    for i, row in enumerate(rows):
        block = row_text(row)
        if i >= limit or used + _size(block) > max_chars:
            body.append(f"... {len(rows) - i} more on the Board tab")
            break
        body.extend(block)
        used += _size(block)
    return "\n".join([*head, *body, board["footer"]])
