"""JSON-ready views of engine state for the API and WebSocket stream."""

from __future__ import annotations

from typing import Any

from .engine import SymbolEngine
from .models import (
    Bar,
    Direction,
    LevelEvent,
    LiquidityLevel,
    StructureBreak,
    SweepEvent,
    Zone,
    ZoneEvent,
)
from .timeutil import fmt_ist

NEAR_ZONE_PCT = 0.35
OVERVIEW_ZONES = 8


def bar_dict(b: Bar) -> dict[str, Any]:
    return {"t": b.start, "o": b.open, "h": b.high, "l": b.low, "c": b.close,
            "v": round(b.volume), "d": round(b.delta)}


def zone_dict(z: Zone) -> dict[str, Any]:
    return {
        "id": z.id, "symbol": z.symbol, "tf": z.tf, "direction": z.direction.value,
        "top": z.top, "bottom": z.bottom, "ob_time": z.ob_time, "created_time": z.created_time,
        "kind": z.break_kind.value, "state": z.state.value, "touches": z.touches, "score": z.score,
        "factors": dict(z.factors), "displacement_atr": z.displacement_atr, "fvg_atr": z.fvg_atr,
        "rvol": z.rvol, "delta_ratio": z.delta_ratio, "swept_liquidity": z.swept_liquidity,
        "htf_aligned": z.htf_aligned, "broken_time": z.broken_time,
    }


def level_dict(lv: LiquidityLevel) -> dict[str, Any]:
    return {"id": lv.id, "tf": lv.tf, "side": lv.side, "source": lv.source, "price": lv.price,
            "count": lv.count, "state": lv.state.value, "created_time": lv.created_time}


def break_dict(brk: StructureBreak) -> dict[str, Any]:
    return {"t": brk.time - brk.tf * 60, "tf": brk.tf, "direction": brk.direction.value,
            "kind": brk.kind.value, "level": brk.level, "swing_time": brk.swing.time}


def sweep_dict(s: SweepEvent) -> dict[str, Any]:
    return {"t": s.time - s.level.tf * 60, "tf": s.level.tf, "direction": s.direction.value,
            "price": s.extreme, "level": s.level.price, "source": s.level.source}


def structure_payload(engine: SymbolEngine, tf: int) -> dict[str, Any]:
    frame = engine.frames[tf]
    return {
        "symbol": engine.symbol,
        "tf": tf,
        "trend": frame.trend.value,
        "zones": [zone_dict(z) for z in engine.zones.for_display()],
        "levels": [level_dict(lv) for lv in frame.liquidity.levels()],
        "breaks": [break_dict(b) for b in frame.breaks],
        "sweeps": [sweep_dict(s) for s in frame.liquidity.recent_sweeps],
    }


def chart_payload(engine: SymbolEngine, tf: int, limit: int) -> dict[str, Any]:
    bars = [bar_dict(b) for b in engine.frames[tf].history.tail(limit)]
    forming = engine.forming(tf)
    if forming is not None and (not bars or forming.start > bars[-1]["t"]):
        bars.append(bar_dict(forming))
    return {**structure_payload(engine, tf), "bars": bars, "price": engine.last_price}


def _nearest(zones: list[Zone], direction: Direction, price: float, min_score: int) -> Zone | None:
    candidates = [z for z in zones if z.direction is direction and z.score >= min_score]
    return min(candidates, key=lambda z: abs(z.distance_pct(price)), default=None)


def _zone_brief(z: Zone | None, price: float) -> dict[str, Any] | None:
    if z is None:
        return None
    return {"id": z.id, "tf": z.tf, "top": z.top, "bottom": z.bottom, "score": z.score,
            "state": z.state.value, "dist": round(z.distance_pct(price), 3)}


def overview_row(engine: SymbolEngine, min_score: int) -> dict[str, Any]:
    price = engine.last_price
    row: dict[str, Any] = {
        "symbol": engine.symbol,
        "price": price,
        "change_pct": None if engine.change_pct() is None else round(engine.change_pct(), 2),
        "trends": {str(tf): engine.trend(tf).value for tf in engine.cfg.timeframes},
        "demand": None, "supply": None, "status": "", "best_score": 0, "ts": engine.last_ts, "zones": [],
    }
    if price is None:
        return row
    active = engine.zones.active()
    nearest = sorted(active, key=lambda z: abs(z.distance_pct(price)))[:OVERVIEW_ZONES]
    row["zones"] = [{**_zone_brief(z, price), "direction": z.direction.value} for z in nearest]
    demand = _nearest(active, Direction.BULL, price, min_score)
    supply = _nearest(active, Direction.BEAR, price, min_score)
    row["demand"], row["supply"] = _zone_brief(demand, price), _zone_brief(supply, price)
    row["best_score"] = max((z.score for z in (demand, supply) if z), default=0)
    row["status"] = _status(demand, supply, price)
    return row


def _status(demand: Zone | None, supply: Zone | None, price: float) -> str:
    for zone, name in ((demand, "demand"), (supply, "supply")):
        if zone is not None and zone.distance_pct(price) == 0:
            return f"in_{name}"
    for zone, name in ((demand, "demand"), (supply, "supply")):
        if zone is not None and 0 < zone.distance_pct(price) <= NEAR_ZONE_PCT:
            return f"near_{name}"
    return ""


def _side_word(direction: Direction) -> str:
    return "demand" if direction is Direction.BULL else "supply"


def alert_for(event: object, high_score: int) -> dict[str, Any] | None:
    """Turn an engine event into a human alert, or None if it is not alert-worthy."""
    if isinstance(event, ZoneEvent):
        return _zone_alert(event, high_score)
    if isinstance(event, SweepEvent):
        lv = event.level
        major = lv.source in ("PDH", "PDL", "EQH", "EQL", "ORH", "ORL")
        back = "below" if lv.side == "BSL" else "above"
        # What happened, not a call: tested, the price did not reverse after a sweep any more often than it
        # kept going (on stocks it more often kept going; ``evidence.ALERT_TESTS``).
        text = f"{lv.tf}m {lv.source} {lv.price:.2f} swept to {event.extreme:.2f}, closed back {back} it"
        return _alert(event.time, lv.symbol, lv.tf, "sweep", event.direction, "high" if major else "info", text,
                      level=round(lv.price, 2), source=lv.source, extreme=round(event.extreme, 2))
    if isinstance(event, StructureBreak):
        word = "bullish" if event.direction is Direction.BULL else "bearish"
        text = f"{event.tf}m {event.kind.value} {word} through {event.level:.2f}"
        severity = "medium" if event.kind.value == "CHoCH" else "info"
        return _alert(event.time, event.symbol, event.tf, event.kind.value, event.direction, severity, text)
    if isinstance(event, LevelEvent) and event.kind == "broken" and event.level.source in ("PDH", "PDL"):
        lv = event.level
        text = f"{lv.source} {lv.price:.2f} taken out and held (breakout, not a sweep)"
        direction = Direction.BULL if lv.side == "BSL" else Direction.BEAR
        return _alert(event.time, lv.symbol, lv.tf, "breakout", direction, "medium", text,
                      level=round(lv.price, 2), source=lv.source)
    return None


def _zone_alert(event: ZoneEvent, high_score: int) -> dict[str, Any] | None:
    z = event.zone
    span = f"{z.bottom:.2f}-{z.top:.2f}"
    side = _side_word(z.direction)
    # The 0-100 score does not rank trades (it was measured), so the text only names a strong zone.
    strong = " (strong zone)" if z.score >= high_score else ""
    if event.kind == "created":
        text = f"New {z.tf}m {side} {span} after {z.break_kind.value}{strong}"
        severity = "medium" if z.score >= high_score else "info"
    elif event.kind == "touched":
        nth = "fresh" if z.touches == 1 else f"retest #{z.touches} of"
        text = f"Price in {nth} {z.tf}m {side} {span}{strong}"
        severity = "high" if z.touches == 1 and z.score >= high_score else "medium"
    elif event.kind == "broken":
        verb = "below" if z.direction is Direction.BULL else "above"
        text = f"{z.tf}m {side} {span} broken - closed {verb} it (invalidated)"
        severity = "high" if z.touches > 0 else "medium"
    else:
        return None
    return _alert(event.time, z.symbol, z.tf, f"zone_{event.kind}", z.direction, severity, text,
                  zone_id=z.id, score=z.score)


def _alert(ts: int, symbol: str, tf: int, kind: str, direction: Direction, severity: str, text: str,
           **extra: Any) -> dict[str, Any]:
    return {"ts": ts, "time": fmt_ist(ts), "symbol": symbol, "tf": tf, "kind": kind,
            "direction": direction.value, "severity": severity, "text": text, **extra}
