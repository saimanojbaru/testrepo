"""Which checks on the setup card actually separate winning zone touches from losing ones?

For every first touch of a zone (the trade ``obscan evaluate`` simulates), take the setup
checks as they stood *before* the touching bar (VWAP, time, zone timeframe, room to the next
liquidity), then measure each trade's edge over time-matched random entries with the same risk.
The sample is split in two by date: a check is only worth trusting if it helps in both halves.

``live=True`` measures what the app actually shows instead: only touches where the live plan
(``build_setup`` right after the touching bar, so the bias filter and the entry-zone choice
apply) names the touched zone, graded as the card grades it, entered at that bar's close.
``target="card"`` exits at the card's first target instead of a fixed multiple of risk.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace

from .config import ScannerConfig
from .engine import Scanner
from .evaluate import (
    EvalConfig,
    Trade,
    _baseline_rs,
    _index_by_minute,
    clustered_se,
    planned_trade,
    zone_entry_stop,
)
from .insights import CHECK_LABELS, build_setup, evidence, grade_of, stop_for, targets_for
from .models import Bar, Direction, Zone, ZoneEvent
from .timeutil import in_session, ist_day, ist_seconds_of_day

TARGETS = ("fixed", "card")


@dataclass(frozen=True, slots=True)
class Touch:
    day: int
    checks: dict[str, bool | None]
    grade: str
    edge: float     # trade R minus the mean R of random entries at the same minute
    r: float = 0.0  # the trade's own R, after any costs
    risk_bps: float = 0.0  # stop distance in basis points of the entry price (costs in R scale with 1/this)
    # Enough to replay the trade later (option repricing, regime splits), exported by ``--json``.
    symbol: str = ""
    direction: str = ""
    entry_ts: int = 0   # start of the touching bar; a close entry fills at entry_ts + 60
    entry: float = 0.0
    stop: float = 0.0
    target: float = 0.0
    exit_ts: int = 0
    outcome: str = ""


@dataclass(frozen=True, slots=True)
class _Pending:
    symbol: str
    index: int
    direction: Direction
    entry: float
    stop: float
    target: float | None
    checks: dict[str, bool | None]
    grade: str


def collect(bars: Iterable[Bar], symbols: list[str], scanner_cfg: ScannerConfig | None = None,
            cfg: EvalConfig | None = None, live: bool = False, target: str = "fixed") -> list[Touch]:
    if target not in TARGETS:
        raise ValueError(f"target must be one of {TARGETS}")
    cfg = cfg or EvalConfig()
    if live and cfg.entry != "close":
        cfg = replace(cfg, entry="close")  # the live alert fires at the bar's close
    scanner = Scanner(symbols, scanner_cfg or ScannerConfig())
    scfg = scanner.cfg
    lowest = min(scfg.timeframes)
    by_symbol: dict[str, list[Bar]] = defaultdict(list)
    pending: list[_Pending] = []
    for bar in sorted(bars, key=lambda b: (b.start, b.symbol)):
        if not in_session(bar.start, scfg.session_open_min, scfg.session_close_min):
            continue
        engine = scanner.engines[bar.symbol]
        same_day = engine.session.day == ist_day(bar.start)
        vwap_before = engine.session.vwap() if same_day else None  # causal: excludes this bar
        by_symbol[bar.symbol].append(bar)
        idx = len(by_symbol[bar.symbol]) - 1
        for ev in scanner.handle(bar):
            if not (isinstance(ev, ZoneEvent) and ev.kind == "touched" and ev.zone.touches == 1):
                continue
            item = (_live_item(engine, bar, idx, ev.zone, target) if live
                    else _study_item(engine, bar, idx, ev.zone, vwap_before, lowest, cfg))
            if item is not None:
                pending.append(item)
    return _score(pending, by_symbol, cfg, scfg.session_close_min)


def _study_item(engine, bar: Bar, idx: int, touched: Zone, vwap_before: float | None, lowest: int,
                cfg: EvalConfig) -> _Pending | None:
    """The checks as they stood before the touching bar, for every first touch."""
    zone = replace(touched, touches=0)
    entry, stop = zone_entry_stop(bar, zone, cfg)
    risk = abs(entry - stop_for(zone))
    if risk <= 0:
        return None
    targets = targets_for(engine, zone.direction, entry, risk)
    rr = abs(targets[0] - entry) / risk if targets else None
    checks = evidence(zone.direction, zone, entry, vwap_before, lowest, rr, bar.start)
    return _Pending(bar.symbol, idx, zone.direction, entry, stop, None, {c.key: c.ok for c in checks},
                    grade_of(checks))


def _live_item(engine, bar: Bar, idx: int, touched: Zone, target: str) -> _Pending | None:
    """What the app shows at the alert: the plan only if it names this zone."""
    setup = build_setup(engine)
    if setup.zone is None or setup.zone.id != touched.id or setup.stop is None:
        return None
    tgt = setup.targets[0] if target == "card" and setup.targets else None
    if target == "card" and tgt is None:
        return None  # the card shows no target: nothing to measure
    return _Pending(bar.symbol, idx, setup.zone.direction, bar.close, setup.stop, tgt,
                    {c.key: c.ok for c in setup.checks}, setup.grade)


def _score(pending: list[_Pending], by_symbol: dict[str, list[Bar]], cfg: EvalConfig,
           close_min: int) -> list[Touch]:
    rng = random.Random(cfg.seed)
    by_minute = _index_by_minute(by_symbol)
    out = []
    for item in pending:
        bars = by_symbol[item.symbol]
        trade: Trade | None = planned_trade(bars, item.index, item.symbol, item.direction, item.entry,
                                            item.stop, item.target, cfg, close_min)
        if trade is None:
            continue
        pool = by_minute[item.symbol].get(ist_seconds_of_day(bars[item.index].start), [])
        base = _baseline_rs(bars, pool, trade, cfg, rng, close_min)
        out.append(Touch(ist_day(bars[item.index].start), item.checks, item.grade,
                         trade.r - sum(base) / len(base), trade.r,
                         abs(trade.entry - trade.stop) / trade.entry * 1e4,
                         trade.symbol, trade.direction, trade.entry_ts, trade.entry, trade.stop,
                         trade.target, trade.exit_ts, trade.outcome))
    return out


def _mean_se(xs: list[float], days: list[int] | None = None) -> tuple[int, float, float]:
    n = len(xs)
    if n < 2:
        return n, (xs[0] if xs else 0.0), 0.0
    return n, sum(xs) / n, clustered_se(xs, days)


def report(touches: list[Touch]) -> str:
    if not touches:
        return "No zone touches in this data."
    days = sorted({t.day for t in touches})
    cut = days[len(days) // 2]
    halves = (("first half", [t for t in touches if t.day < cut]),
              ("second half", [t for t in touches if t.day >= cut]))

    def cell(sel: list[Touch]) -> str:
        n, m, se = _mean_se([t.edge for t in sel], [t.day for t in sel])
        return f"n={n:<5} {m:+.3f}R ±{se:.3f}"

    def raw(sel: list[Touch]) -> str:
        n, m, se = _mean_se([t.r for t in sel], [t.day for t in sel])
        return f"{m:+.3f}R ±{se:.3f}"

    lines = [f"{len(touches)} first touches; edge = trade R minus random entries at the same minute",
             "(± is one standard error, clustered by day)", ""]
    lines.append(f"{'check':<28} {'half':<12} {'passes':<24} fails")
    for key, label in CHECK_LABELS.items():
        for name, part in halves:
            yes = [t for t in part if t.checks.get(key) is True]
            no = [t for t in part if t.checks.get(key) is False]
            lines.append(f"{label:<28} {name:<12} {cell(yes):<24} {cell(no)}")
    lines += ["", "By grade (edge over random entries):"]
    for grade in "ABC":
        row = "  ".join(f"{name}: {cell([t for t in part if t.grade == grade])}" for name, part in halves)
        lines.append(f"  {grade}  {row}")
    lines += ["", "By grade (trade R itself, after any costs):"]
    for grade in "ABC":
        row = "  ".join(f"{name}: {raw([t for t in part if t.grade == grade])}" for name, part in halves)
        lines.append(f"  {grade}  {row}")
    return "\n".join(lines)
