"""One decision per stock: which side, where to enter, where it is wrong, where to take profit.

The engine finds zones; this module turns them into the plan a trader reads in two seconds:
bias from structure, VWAP and the day's move; the nearest zone on that side as the entry;
stop beyond the zone (the same rule ``obscan evaluate`` tests); a fixed 2R target, the exit every
measured number used; the next liquidity or opposing zone beyond the entry as context (``targets``:
the grade's "room" check asks whether the first is at least 2R away); and a short checklist whose
items are the ones that separated winners from losers on real NSE data (see ``grade_of``).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from .engine import SymbolEngine
from .evidence import PLAN_RR
from .models import Direction, LevelState, Trend, Zone
from .sectors import is_index
from .timeutil import ist_seconds_of_day

NEAR_PCT = 0.35          # within this % of the zone counts as "approaching"
FAR_PCT = 2.0            # zones further than this are not a plan for today
STOP_BUFFER_FRAC = 0.1   # of zone height beyond the far edge (same as the evaluator)
MOVE_FLAT_PCT = 0.15     # a day move smaller than this is "flat"
MIN_TARGET_R = 0.5       # levels closer than half a risk unit are noise, not targets
BIAS_THRESHOLD = 2

# The grade uses only checks that separated winning from losing first touches on 13 months of
# real NSE 1-minute data, in both halves of the sample, against time-matched random entries
# (README, "Setup grade"; rerun with ``obscan calibrate``). Higher-timeframe agreement, market
# breadth and relative strength were tested too and made no difference, so they are not here.
CHECK_LABELS = {
    "time": "13:00-15:30 window",
    "tf_low": "Fast-timeframe zone",
    "vwap": "Right side of VWAP",
    "room": "Room to first target (2R+)",
    "fresh": "Zone untested",
}
CORE_CHECKS = ("tf_low", "vwap", "room")
AFTERNOON_SEC = 13 * 3600

# Indices get no trade plan: the same zone rules lost to random entries on all six of them
# (README, "Indices"), so an index is shown for direction and levels only.
INDEX_NOTE = ("Market context, not a trade signal. On 13 months of 1-minute data, zone trades on all six "
              "indices did 0.06R a trade worse than random ones at the same minute (7,390 touches), while the "
              "same rules did 0.08R better on stocks.")


@dataclass(frozen=True, slots=True)
class Check:
    key: str
    ok: bool | None  # None: not enough data to say

    @property
    def label(self) -> str:
        return CHECK_LABELS[self.key]


@dataclass(frozen=True, slots=True)
class Setup:
    symbol: str
    price: float | None
    bias: str                    # bull | bear | neutral
    bias_score: int
    reasons: tuple[str, ...]
    state: str                   # in_zone | approaching | extended | no_zone | mixed | caution | waiting
    zone: Zone | None = None
    entry: float | None = None
    stop: float | None = None
    targets: tuple[float, ...] = ()   # structural levels beyond the entry: context, not the exit
    rr: float | None = None            # reward:risk to the first of them (the "room" check)
    target: float | None = None        # the plan's exit: entry +/- PLAN_RR x risk, as tested
    checks: tuple[Check, ...] = ()
    grade: str = "-"
    action: str = ""
    vwap: float | None = None
    move_open: float | None = None
    distance_pct: float | None = None
    support: Zone | None = None     # indices: nearest demand at or below price
    resistance: Zone | None = None  # indices: nearest supply at or above price


# ----- pure helpers (also used by the calibration study) ------------------------------
def bias_of(trends: dict[int, Trend], price: float, vwap: float | None,
            move_open: float | None) -> tuple[str, int, tuple[str, ...]]:
    score, reasons = 0, []
    for tf, trend in sorted(trends.items()):
        if trend is Trend.UP:
            score, reasons = score + 1, [*reasons, f"{tf}m structure up"]
        elif trend is Trend.DOWN:
            score, reasons = score - 1, [*reasons, f"{tf}m structure down"]
    if vwap is not None and price != vwap:
        above = price > vwap
        score += 1 if above else -1
        reasons.append("above VWAP" if above else "below VWAP")
    if move_open is not None and abs(move_open) >= MOVE_FLAT_PCT:
        score += 1 if move_open > 0 else -1
        reasons.append(f"{move_open:+.2f}% from open")
    bias = "bull" if score >= BIAS_THRESHOLD else "bear" if score <= -BIAS_THRESHOLD else "neutral"
    return bias, score, tuple(reasons)


def stop_for(zone: Zone) -> float:
    height = zone.top - zone.bottom
    if zone.direction is Direction.BULL:
        return zone.bottom - STOP_BUFFER_FRAC * height
    return zone.top + STOP_BUFFER_FRAC * height


def entry_for(zone: Zone, price: float) -> float:
    if zone.bottom <= price <= zone.top:
        return price
    return zone.top if zone.direction is Direction.BULL else zone.bottom


def evidence(direction: Direction, zone: Zone, price: float, vwap: float | None, lowest_tf: int,
             rr: float | None, ts: int | None) -> tuple[Check, ...]:
    vwap_ok = None if vwap is None else (price - vwap) * direction.sign > 0
    return (
        Check("time", None if ts is None else ist_seconds_of_day(ts) >= AFTERNOON_SEC),
        Check("tf_low", zone.tf == lowest_tf),
        Check("vwap", vwap_ok),
        Check("room", None if rr is None else rr >= 2.0),
        Check("fresh", zone.touches == 0 or (zone.touches == 1 and zone.bottom <= price <= zone.top)),
    )


def grade_of(checks: tuple[Check, ...]) -> str:
    """A: afternoon and 2+ core checks. B: one of the two. C: neither. Retests are never
    above C: the calibration measured first touches only."""
    passed = {c.key for c in checks if c.ok}
    if "fresh" not in passed:
        return "C"
    core = sum(1 for k in CORE_CHECKS if k in passed)
    afternoon = "time" in passed
    if afternoon and core >= 2:
        return "A"
    return "B" if afternoon or core >= 2 else "C"


def targets_for(engine: SymbolEngine, direction: Direction, entry: float, risk: float) -> tuple[float, ...]:
    """Next resting liquidity and opposing zones beyond the entry, nearest first."""
    bull = direction is Direction.BULL
    prices: list[float] = []
    for frame in engine.frames.values():
        for lv in frame.liquidity.levels():
            if lv.state is LevelState.ACTIVE and lv.side == ("BSL" if bull else "SSL"):
                prices.append(lv.price)
    for z in engine.zones.active():
        if z.direction is not direction:
            prices.append(z.bottom if bull else z.top)
    floor = MIN_TARGET_R * risk
    ahead = sorted(p for p in prices if (p - entry) * direction.sign > floor)
    if not bull:
        ahead.reverse()
    merged: list[float] = []
    for p in ahead:
        if not merged or abs(p - merged[-1]) > 0.25 * risk:
            merged.append(p)
    return tuple(merged[:2])


# ----- the plan -----------------------------------------------------------------------
def build_setup(engine: SymbolEngine) -> Setup:
    price = engine.last_price
    if price is None:
        return Setup(engine.symbol, None, "neutral", 0, (), "waiting", action="Waiting for the first price.")
    forming = engine.forming_1m()
    vwap = engine.session.vwap(forming)
    move_open = engine.session.change_from_open(price, forming)
    trends = {tf: engine.trend(tf) for tf in engine.cfg.timeframes}
    bias, score, reasons = bias_of(trends, price, vwap, move_open)
    base = {"symbol": engine.symbol, "price": price, "bias": bias, "bias_score": score, "reasons": reasons,
            "vwap": vwap, "move_open": move_open}
    active = engine.zones.active()
    if is_index(engine.symbol):
        return _index_context(base, active, price)
    if bias == "neutral":
        inside = _containing(active, price)
        return Setup(**base, state="mixed", zone=inside, action=_mixed_text(reasons, inside))
    against = _containing(active, price, opposite_of=bias)
    direction = Direction(bias)
    zone = _entry_zone(active, direction, price)
    if zone is None:
        return Setup(**base, state="no_zone", action=_no_zone_text(direction))
    entry, stop = entry_for(zone, price), stop_for(zone)
    risk = abs(entry - stop)
    targets = targets_for(engine, direction, entry, risk)
    rr = abs(targets[0] - entry) / risk if targets and risk > 0 else None
    checks = evidence(direction, zone, price, vwap, min(engine.cfg.timeframes), rr, engine.last_ts)
    dist = zone.distance_pct(price)
    state = "caution" if against else "in_zone" if dist == 0 else "approaching" if dist <= NEAR_PCT else "extended"
    target = entry + PLAN_RR * risk if direction is Direction.BULL else entry - PLAN_RR * risk
    setup = Setup(**base, state=state, zone=zone, entry=entry, stop=stop, targets=targets, rr=rr, target=target,
                  checks=checks, grade=grade_of(checks), distance_pct=dist)
    return _with_action(setup, against)


def _index_context(base: dict, zones: list[Zone], price: float) -> Setup:
    """Direction and the nearest levels either side, without entry, stop, targets or grade."""
    support = min((z for z in zones if z.direction is Direction.BULL and z.bottom <= price),
                  key=lambda z: z.distance_pct(price), default=None)
    resistance = min((z for z in zones if z.direction is Direction.BEAR and z.top >= price),
                     key=lambda z: z.distance_pct(price), default=None)
    head = {"bull": "Up", "bear": "Down"}.get(base["bias"], "Mixed")
    why = ", ".join(base["reasons"]) or "no structure yet"
    parts = [f"{head}: {why}."]
    if support is not None and resistance is not None and support.top > resistance.bottom:
        # Price sits where a demand and a supply zone overlap: one contested band, not two levels.
        low, high = min(support.bottom, resistance.bottom), max(support.top, resistance.top)
        parts.append(f"Demand and supply overlap at {_px(low)}–{_px(high)}: a contested area, not a level.")
        return Setup(**base, state="index", support=support, resistance=resistance, action=" ".join(parts))
    for label, z in (("Support", support), ("Resistance", resistance)):
        if z is not None:
            where = "price is inside" if z.bottom <= price <= z.top else f"{z.distance_pct(price):.2f}% away"
            kind = "demand" if z.direction is Direction.BULL else "supply"
            parts.append(f"{label} {_px(z.bottom)}–{_px(z.top)} ({z.tf}m {kind}, {where}).")
    return Setup(**base, state="index", support=support, resistance=resistance, action=" ".join(parts))


def _containing(zones: list[Zone], price: float, opposite_of: str | None = None) -> Zone | None:
    for z in zones:
        if z.bottom <= price <= z.top and (opposite_of is None or z.direction.value != opposite_of):
            return z
    return None


def _entry_zone(zones: list[Zone], direction: Direction, price: float) -> Zone | None:
    """Nearest zone on the bias side that price has not broken, within today's reach."""
    candidates = [z for z in zones if z.direction is direction and 0 <= z.distance_pct(price) <= FAR_PCT]
    return min(candidates, key=lambda z: (z.touches > 0, round(z.distance_pct(price), 2), -z.score), default=None)


def _px(v: float) -> str:
    return f"{v:,.2f}"


def _with_action(s: Setup, against: Zone | None) -> Setup:
    z = s.zone
    assert z is not None and s.entry is not None and s.stop is not None
    bull = s.bias == "bull"
    side, leg, opt = ("demand", "long", "CE") if bull else ("supply", "short", "PE")
    span = f"{_px(z.bottom)}–{_px(z.top)}"
    tgt = f"target {_px(s.target)} (2R, as tested)" if s.target is not None else "no target"
    if s.targets and s.rr:
        tgt += f"; next level {_px(s.targets[0])} (1:{s.rr:.1f})"
    if s.state == "caution" and against is not None:
        text = (f"Inside a {against.tf}m {'supply' if bull else 'demand'} zone against the trend. "
                f"Let it resolve before a {leg}.")
    elif s.state == "in_zone":
        text = (f"In the {z.tf}m {side} {span} now. {leg.title()} ({opt}) only on a reaction candle; "
                f"stop {_px(s.stop)}, {tgt}.")
    elif s.state == "approaching":
        text = (f"{s.distance_pct:.2f}% from {z.tf}m {side} {span}. Wait for the pullback; "
                f"stop {_px(s.stop)}, {tgt}.")
    else:
        text = f"Extended {s.distance_pct:.2f}% from the {z.tf}m {side} {span}. Don't chase; wait for a pullback."
    return replace(s, action=text)


def _no_zone_text(direction: Direction) -> str:
    if direction is Direction.BULL:
        return "Uptrend, but no untested demand within reach. Wait for a new zone."
    return "Downtrend, but no untested supply within reach. Wait for a new zone."


def _mixed_text(reasons: tuple[str, ...], inside: Zone | None) -> str:
    where = f" Price is inside a {inside.tf}m {'demand' if inside.direction is Direction.BULL else 'supply'}." \
        if inside else ""
    why = ", ".join(reasons) if reasons else "no structure yet"
    return f"Mixed signals ({why}). No side has the edge; stand aside.{where}"

