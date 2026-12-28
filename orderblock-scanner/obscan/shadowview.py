"""The shadow bucket's words and numbers for the Signals tab and Telegram: an open position, a check, a finished
trade and an experiment's tally, from the rows ``obscan.shadow`` keeps. Display only: nothing here decides, prices
or records a trade.

Every fill and exit is looked at twice (``obscan.shadow``): t+0, the quote asked at the decision or exit moment (the
next minute's open, a faster fill than the backtest's), and t+60s, about the next minute's close. The backtest fills
at the close of the next 1-minute candle, so t+60s is the backtest-equivalent fill, and its result is the one to set
against the backtest."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .timeutil import day_start_utc, ist_day, ist_seconds_of_day

LOOKS = {"t60": "the backtest-equivalent fill (t+60s)", "t0": "the faster fill (t+0)"}


def tally(closed: list[dict[str, Any]], when: str) -> dict[str, Any]:
    """The closed trades' results at one look, ``t0`` or ``t60``, in rupees after costs: at last prices (count,
    wins, mean and total) and at the quotes (mean). A trade without a result at that look is left out of it."""
    rows = [r for r in closed if net(r, "net_last", when) is not None]
    nets = [float(net(r, "net_last", when) or 0.0) for r in rows]
    at_quotes = [q for r in rows if (q := net(r, "net_quotes", when)) is not None]
    return {"n": len(rows), "wins": sum(1 for x in nets if x > 0),
            "mean_net": round(sum(nets) / len(nets), 2) if nets else None, "total_net": round(sum(nets), 2),
            "mean_net_quotes": round(sum(at_quotes) / len(at_quotes), 2) if at_quotes else None,
            "label": LOOKS[when]}


def position_view(pos: dict[str, Any]) -> dict[str, Any]:
    d, legs = pos["decision"], pos["legs"]
    names = ", ".join(f"{'sell' if leg['side'] < 0 else 'buy'} {leg['strike']:.0f} {leg['kind']} at "
                      f"{leg['in']['t0']['last']:,.2f}" for leg in legs) + " (t+0)"
    if pos["experiment"] == "eve_condor":
        k, p = float(d["k"]), float(d["p"])
        exit_text = (pos.get("exit_reason") or "") if pos.get("exit_at") else (
            f"on the expiry day it closes the minute after NIFTY closes outside {k - p:,.2f} to {k + p:,.2f}, "
            "else at 15:20")
        text = f"{pos['lots']} lots: {names}. Credit {d['credit']:,.2f}; K {k:,.0f}, P {p:,.2f}; {exit_text}."
    else:
        text = (f"{pos['lots']} lots: {names} (z {d['z']:+.2f} at the {d['bar']} bar). Exit at "
                f"{hhmm(pos.get('exit_at'))}, {pos.get('exit_reason') or ''}.")
    return {"id": pos["id"], "state": pos["state"], "since": day_hhmm(int(pos["in_at"])), "lots": pos["lots"],
            "text": text, "gaps": len(pos.get("gaps", []))}


def check_view(c: dict[str, Any]) -> dict[str, Any]:
    words = {"none": "no signal", "held": "a signal, but a position is open", "bought": "bought",
             "entered": "entered", "skipped": "skipped", "missed": "missed", "closed": "closed"}
    detail = str(c.get("note") or "")
    if c.get("z") is not None:
        detail = f"z {c['z']:+.2f}" + (f"; {detail}" if detail else "")
    return {"when": day_hhmm(int(c.get("ts") or 0)), "bar": c.get("bar") or "",
            "action": words.get(str(c.get("action")), str(c.get("action"))), "detail": detail}


def trade_view(r: dict[str, Any]) -> dict[str, Any]:
    legs = r.get("legs") or []
    what = ", ".join(f"{'sell' if leg['side'] < 0 else 'buy'} {leg['strike']:.0f} {leg['kind']}" for leg in legs)
    return {"day": day_hhmm(day_start_utc(int(r.get("day") or 0)))[:6], "status": r.get("status"),
            "what": f"{r.get('lots')} lots: {what}" if legs else "",
            "exit": r.get("exit_reason") or "", "note": r.get("note") or "; ".join(r.get("notes") or []),
            "net_last": net(r, "net_last"), "net_quotes": net(r, "net_quotes"),
            "net_last_t60": net(r, "net_last", "t60"), "net_quotes_t60": net(r, "net_quotes", "t60")}


def net(r: dict[str, Any], key: str, when: str = "t0") -> float | None:
    value = ((r.get("pnl") or {}).get(when) or {}).get(key)
    return float(value) if value is not None else None


def hhmm(ts: int | None) -> str:
    if ts is None:
        return "--:--"
    return clock_text(ist_seconds_of_day(int(ts)) // 60)


def day_hhmm(ts: int) -> str:
    return (date(1970, 1, 1) + timedelta(days=ist_day(ts))).strftime("%d %b ") + hhmm(ts)


def clock_text(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def day_text(expiry: int | None) -> str:
    return "unknown" if expiry is None else day_hhmm(expiry)[:6]
