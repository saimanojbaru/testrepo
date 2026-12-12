"""Zone strength score (0-100) built from independent, explainable factors.

Each factor is normalised to [0, 1] and multiplied by its weight; the breakdown is stored
on the zone so the UI can show *why* a zone scored what it did.
"""

from __future__ import annotations

from dataclasses import replace

from .config import ScoreWeights
from .models import Zone, ZoneState

DISPLACEMENT_FULL_ATR = 2.0  # body of 2x ATR earns full displacement points
FVG_FULL_ATR = 0.5
RVOL_FULL = 2.0  # impulse volume at 2x the prior average earns full volume points
DELTA_FULL = 0.3  # 30% net aggressor imbalance in the impulse earns full delta points

FRESHNESS = {
    ZoneState.FRESH: 1.0,
    ZoneState.TESTED: 0.5,
    ZoneState.PARTIAL: 0.2,
    ZoneState.BROKEN: 0.0,
}


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def factor_values(zone: Zone) -> dict[str, float]:
    fvg = 0.0 if zone.fvg_atr <= 0 else 0.5 + 0.5 * _clamp(zone.fvg_atr / FVG_FULL_ATR)
    htf = 0.5 if zone.htf_aligned is None else (1.0 if zone.htf_aligned else 0.0)
    return {
        "displacement": _clamp(zone.displacement_atr / DISPLACEMENT_FULL_ATR),
        "fvg": fvg,
        "volume": _clamp((zone.rvol - 1.0) / (RVOL_FULL - 1.0)),
        "delta": _clamp(zone.delta_ratio / DELTA_FULL),
        "sweep": 1.0 if zone.swept_liquidity else 0.0,
        "htf": htf,
        "freshness": FRESHNESS[zone.state],
    }


def rescore(zone: Zone, weights: ScoreWeights) -> Zone:
    values = factor_values(zone)
    w = weights.as_dict()
    total = weights.total()
    points = {name: w[name] * value * 100 / total for name, value in values.items()}
    score = int(round(sum(points.values())))
    factors = tuple((name, round(pts, 1)) for name, pts in points.items())
    return replace(zone, score=score, factors=factors)
