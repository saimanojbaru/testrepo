"""Links between stocks and the indices they belong to.

* ``plan_impact`` - what a stock reaching its plan's target or stop would add to each index it
  belongs to, all else unchanged: points = k x (price change), with k the index points per rupee
  from the fitted basket (see ``drivers``). A first-order estimate: the weights are fitted, they
  drift between rebalances, and the other members never stand still. Not a forecast.
* ``flip_map`` - the reverse: for an index, how far each heavy member would have to move on its
  own (one member, everything else unchanged) to shift the index by a given number of points, and
  which of them are at a zone right now (a heavyweight at a demand zone can hold the index up; at
  a supply zone it can cap it).

Breadth and concentration are shown as descriptions only: the pre-registered test found that
they do not predict the index's next move.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .drivers import PriceBook, basket, weights_of
from .insights import Setup

MIN_SHARE = 0.01        # below 1% of an index a stock's plan moves it by noise-sized amounts
FLIP_MEMBERS = 8
FLIP_PCT_OF_LEVEL = 0.25  # default question: what moves the index by 0.25% of its level
NEAR_STATES = ("in_zone", "approaching")


def _k(index: str, symbol: str) -> float | None:
    b = basket(index)
    if b is None:
        return None
    return next((m.k for m in b.members if m.symbol == symbol), None)


def plan_impact(symbol: str, entry: float, stop: float, target: float | None) -> list[dict[str, Any]]:
    rows = []
    for index, share in weights_of(symbol):
        if share < MIN_SHARE:
            continue
        k = _k(index, symbol)
        if k is None:  # pragma: no cover - weights_of only lists basket members
            continue
        rows.append({"index": index, "share": round(share, 4),
                     "at_target": None if target is None else round(k * (target - entry), 2),
                     "at_stop": round(k * (stop - entry), 2)})
    return rows


def impact_text(rows: list[dict[str, Any]], top: int = 2) -> str:
    parts = []
    for r in rows[:top]:
        tgt = f"{r['at_target']:+.1f}" if r["at_target"] is not None else "?"
        parts.append(f"{r['index']} {tgt} pts at target / {r['at_stop']:+.1f} at stop")
    return "; ".join(parts)


def flip_map(index: str, book: PriceBook, setups: Mapping[str, Setup],
             points: float | None = None) -> dict[str, Any] | None:
    b = basket(index)
    level = book.last.get(index)
    if b is None or not level:
        return None
    if points is None:
        points = _nice(level * FLIP_PCT_OF_LEVEL / 100)
    caps = [(m, m.k * book.last[m.symbol]) for m in b.members if book.last.get(m.symbol)]
    total = sum(c for _, c in caps) or 1.0
    caps.sort(key=lambda x: -x[1])
    members = []
    for m, cap in caps[:FLIP_MEMBERS]:
        row: dict[str, Any] = {"symbol": m.symbol, "share": round(cap / total, 4),
                               "pct": round(points / cap * 100, 2)}
        setup = setups.get(m.symbol)
        if setup is not None and setup.zone is not None and setup.state in NEAR_STATES:
            role = "support" if setup.zone.direction.value == "bull" else "cap"
            row["zone"] = {"state": setup.state, "role": role, "tf": setup.zone.tf,
                           "bottom": setup.zone.bottom, "top": setup.zone.top, "grade": setup.grade}
        members.append(row)
    return {"index": index, "level": level, "points": points, "members": members}


def flip_text(fm: dict[str, Any]) -> str:
    lines = [f"To move {fm['index']} by {fm['points']:g} pts, one member alone would need "
             "(estimated weights, everything else unchanged):"]
    for m in fm["members"]:
        zone = ""
        if "zone" in m:
            z = m["zone"]
            where = "in" if z["state"] == "in_zone" else "near"
            zone = f"  [{where} {z['tf']}m {'demand' if z['role'] == 'support' else 'supply'}: can {z['role']} it]"
        lines.append(f"{m['symbol']} {m['pct']:.1f}% ({m['share'] * 100:.0f}% of the index){zone}")
    return "\n".join(lines)


def _nice(x: float) -> float:
    """Round to 1, 2 or 5 times a power of ten, so the question reads naturally (65 -> 50)."""
    if x <= 0:
        return 1.0
    mag = 10 ** (len(str(int(x))) - 1)
    for step in (5, 2, 1):
        if x >= step * mag:
            return float(step * mag)
    return float(mag)  # pragma: no cover - x >= mag always
