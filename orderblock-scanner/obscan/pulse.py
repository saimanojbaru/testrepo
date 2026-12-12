"""The market at a glance: every symbol as a live tile, breadth, sectors and today's best setups.

Pure functions over the scanner's engines and the setups built from them, so the desktop
server, the phone and the Telegram bot all show the same picture.
"""

from __future__ import annotations

from statistics import fmean
from typing import Any

from .engine import Scanner, SymbolEngine
from .insights import Setup
from .sectors import INDEX, sector_of
from .settings import display_symbol

SPARK_POINTS = 32
PICK_STATES = ("in_zone", "approaching")
STATE_ORDER = {"in_zone": 0, "approaching": 1, "caution": 2, "extended": 3, "no_zone": 4, "mixed": 5, "waiting": 6}
GRADE_ORDER = {"A": 0, "B": 1, "C": 2, "-": 3}
MAX_PICKS = 6
FLAT_PCT = 0.05
RECENT_SWEEP_SEC = 30 * 60


def _r(v: float | None, nd: int = 2) -> float | None:
    return None if v is None else round(v, nd)


def setup_dict(s: Setup) -> dict[str, Any]:
    z = s.zone
    return {
        "bias": s.bias, "bias_score": s.bias_score, "reasons": list(s.reasons), "state": s.state,
        "grade": s.grade, "action": s.action, "entry": _r(s.entry), "stop": _r(s.stop),
        "targets": [_r(t) for t in s.targets], "rr": _r(s.rr, 1), "dist": _r(s.distance_pct, 3),
        "zone": None if z is None else {"id": z.id, "tf": z.tf, "direction": z.direction.value, "top": z.top,
                                        "bottom": z.bottom, "score": z.score, "state": z.state.value,
                                        "touches": z.touches},
        "checks": [{"key": c.key, "label": c.label, "ok": c.ok} for c in s.checks],
    }


def _spark(engine: SymbolEngine) -> list[float]:
    path = engine.session.path_pct()
    if len(path) > SPARK_POINTS:
        step = len(path) / SPARK_POINTS
        path = [path[int(i * step)] for i in range(SPARK_POINTS - 1)] + [path[-1]]
    return [round(p, 2) for _, p in path]


def _last_break(engine: SymbolEngine) -> dict[str, Any] | None:
    frame = engine.frames[min(engine.cfg.timeframes)]
    if not frame.breaks:
        return None
    b = frame.breaks[-1]
    return {"kind": b.kind.value, "direction": b.direction.value, "t": b.time}


def _recent_sweep(engine: SymbolEngine) -> dict[str, Any] | None:
    now = engine.last_ts or 0
    sweeps = [s for f in engine.frames.values() for s in f.liquidity.recent_sweeps if now - s.time <= RECENT_SWEEP_SEC]
    if not sweeps:
        return None
    s = max(sweeps, key=lambda x: x.time)
    return {"direction": s.direction.value, "source": s.level.source, "price": s.level.price, "t": s.time}


def tile(engine: SymbolEngine, setup: Setup) -> dict[str, Any]:
    chg = engine.change_pct()
    forming = engine.forming_1m()
    vwap = setup.vwap
    return {
        "symbol": engine.symbol, "name": display_symbol(engine.symbol), "sector": sector_of(engine.symbol),
        "price": engine.last_price, "ts": engine.last_ts, "chg": _r(chg),
        "move": _r(setup.move_open if setup.move_open is not None
                   else engine.session.change_from_open(engine.last_price, forming)),
        "vwap": _r(vwap), "above_vwap": None if vwap is None or engine.last_price is None else engine.last_price > vwap,
        "high": None if engine.session.high == float("-inf") else engine.session.high,
        "low": None if engine.session.low == float("inf") else engine.session.low,
        "prev_close": engine.prev_close,
        "trends": {str(tf): engine.trend(tf).value for tf in engine.cfg.timeframes},
        "brk": _last_break(engine), "sweep": _recent_sweep(engine), "spark": _spark(engine),
        "setup": setup_dict(setup),
    }


def _sectors(tiles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for t in tiles:
        if t["chg"] is not None and t["sector"] != INDEX:
            groups.setdefault(t["sector"], []).append(t)
    out = []
    for name, members in groups.items():
        ranked = sorted(members, key=lambda t: t["chg"], reverse=True)
        out.append({"name": name, "chg": round(fmean(t["chg"] for t in members), 2), "n": len(members),
                    "up": sum(t["chg"] > FLAT_PCT for t in members), "down": sum(t["chg"] < -FLAT_PCT for t in members),
                    "leader": ranked[0]["symbol"], "laggard": ranked[-1]["symbol"]})
    return sorted(out, key=lambda s: s["chg"], reverse=True)


def _picks(tiles: list[dict[str, Any]]) -> list[str]:
    live = [t for t in tiles if t["setup"]["state"] in PICK_STATES and t["setup"]["grade"] in ("A", "B")]
    live.sort(key=lambda t: (GRADE_ORDER[t["setup"]["grade"]], STATE_ORDER[t["setup"]["state"]],
                             -(t["setup"]["rr"] or 0)))
    return [t["symbol"] for t in live[:MAX_PICKS]]


def snapshot(scanner: Scanner, setups: dict[str, Setup], with_paths: bool = False) -> dict[str, Any]:
    tiles = [tile(e, setups[s]) for s, e in scanner.engines.items() if s in setups]
    stocks = [t for t in tiles if t["chg"] is not None and t["sector"] != INDEX]
    for rank, t in enumerate(sorted(stocks, key=lambda t: t["chg"], reverse=True), start=1):
        t["rank"] = rank
    breadth = {
        "up": sum(t["chg"] > FLAT_PCT for t in stocks), "down": sum(t["chg"] < -FLAT_PCT for t in stocks),
        "bull": sum(t["setup"]["bias"] == "bull" for t in stocks),
        "bear": sum(t["setup"]["bias"] == "bear" for t in stocks), "n": len(stocks),
    }
    breadth["flat"] = breadth["n"] - breadth["up"] - breadth["down"]
    out: dict[str, Any] = {"breadth": breadth, "sectors": _sectors(tiles), "tiles": tiles, "picks": _picks(tiles),
                           "ts": max((t["ts"] or 0 for t in tiles), default=0)}
    if with_paths:
        step = 1 if len(tiles) <= 20 else 2 if len(tiles) <= 80 else 5
        out["paths"] = {e.symbol: [(m, round(p, 2)) for m, p in e.session.path_pct(step)]
                        for e in scanner.engines.values()}
    return out
