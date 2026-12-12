"""Which checks on the setup card actually separate winning zone touches from losing ones?

For every first touch of a zone (the trade ``obscan evaluate`` simulates), take the setup
checks as they stood *before* the touching bar (VWAP, time, zone timeframe, room to the next
liquidity), then measure each trade's edge over time-matched random entries with the same risk.
The sample is split in two by date: a check is only worth trusting if it helps in both halves.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace

from .config import ScannerConfig
from .engine import Scanner
from .evaluate import EvalConfig, _baseline_rs, _index_by_minute, _zone_trade
from .insights import CHECK_LABELS, evidence, grade_of, stop_for, targets_for
from .models import Bar, Zone, ZoneEvent
from .timeutil import in_session, ist_day, ist_seconds_of_day


@dataclass(frozen=True, slots=True)
class Touch:
    day: int
    checks: dict[str, bool | None]
    grade: str
    edge: float  # trade R minus the mean R of random entries at the same minute


def collect(bars: Iterable[Bar], symbols: list[str], scanner_cfg: ScannerConfig | None = None,
            cfg: EvalConfig | None = None) -> list[Touch]:
    cfg = cfg or EvalConfig()
    scanner = Scanner(symbols, scanner_cfg or ScannerConfig())
    scfg = scanner.cfg
    lowest = min(scfg.timeframes)
    by_symbol: dict[str, list[Bar]] = defaultdict(list)
    pending: list[tuple[str, int, Zone, dict[str, bool | None], str]] = []
    for bar in sorted(bars, key=lambda b: (b.start, b.symbol)):
        if not in_session(bar.start, scfg.session_open_min, scfg.session_close_min):
            continue
        engine = scanner.engines[bar.symbol]
        same_day = engine.session.day == ist_day(bar.start)
        vwap_before = engine.session.vwap() if same_day else None  # causal: excludes this bar
        by_symbol[bar.symbol].append(bar)
        for ev in scanner.handle(bar):
            if not (isinstance(ev, ZoneEvent) and ev.kind == "touched" and ev.zone.touches == 1):
                continue
            zone = replace(ev.zone, touches=0)
            bull = zone.direction.sign > 0
            entry = min(zone.top, bar.open) if bull else max(zone.bottom, bar.open)  # as the evaluator
            risk = abs(entry - stop_for(zone))
            if risk <= 0:
                continue
            targets = targets_for(engine, zone.direction, entry, risk)
            rr = abs(targets[0] - entry) / risk if targets else None
            checks = evidence(zone.direction, zone, entry, vwap_before, lowest, rr, bar.start)
            pending.append((bar.symbol, len(by_symbol[bar.symbol]) - 1, ev.zone,
                            {c.key: c.ok for c in checks}, grade_of(checks)))
    return _score(pending, by_symbol, cfg, scfg.session_close_min)


def _score(pending: list, by_symbol: dict[str, list[Bar]], cfg: EvalConfig, close_min: int) -> list[Touch]:
    rng = random.Random(cfg.seed)
    by_minute = _index_by_minute(by_symbol)
    out = []
    for symbol, i, zone, checks, grade in pending:
        bars = by_symbol[symbol]
        trade = _zone_trade(bars, i, zone, cfg, close_min)
        if trade is None:
            continue
        pool = by_minute[symbol].get(ist_seconds_of_day(bars[i].start), [])
        base = _baseline_rs(bars, pool, trade, cfg, rng, close_min)
        out.append(Touch(ist_day(bars[i].start), checks, grade, trade.r - sum(base) / len(base)))
    return out


def _mean_se(xs: list[float]) -> tuple[int, float, float]:
    n = len(xs)
    if n < 2:
        return n, (xs[0] if xs else 0.0), 0.0
    m = sum(xs) / n
    return n, m, math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1) / n)


def report(touches: list[Touch]) -> str:
    if not touches:
        return "No zone touches in this data."
    days = sorted({t.day for t in touches})
    cut = days[len(days) // 2]
    halves = (("first half", [t for t in touches if t.day < cut]),
              ("second half", [t for t in touches if t.day >= cut]))

    def cell(sel: list[Touch]) -> str:
        n, m, se = _mean_se([t.edge for t in sel])
        return f"n={n:<5} {m:+.3f}R ±{se:.3f}"

    lines = [f"{len(touches)} first touches; edge = trade R minus random entries at the same minute", ""]
    lines.append(f"{'check':<28} {'half':<12} {'passes':<24} fails")
    for key, label in CHECK_LABELS.items():
        for name, part in halves:
            yes = [t for t in part if t.checks.get(key) is True]
            no = [t for t in part if t.checks.get(key) is False]
            lines.append(f"{label:<28} {name:<12} {cell(yes):<24} {cell(no)}")
    lines += ["", "By grade:"]
    for grade in "ABC":
        row = "  ".join(f"{name}: {cell([t for t in part if t.grade == grade])}" for name, part in halves)
        lines.append(f"  {grade}  {row}")
    return "\n".join(lines)
