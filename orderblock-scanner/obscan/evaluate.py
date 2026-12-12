"""Edge test: do first touches of zones beat random entries with identical risk?

For every first touch of a zone, simulate the textbook trade on the underlying:
  entry  = the zone's proximal edge (or the open, if price gapped into the zone)
  stop   = just beyond the distal edge
  target = ``rr`` x risk, exit at timeout or before the session close.
Then run the same trade (same direction, same risk as a % of price, same rules) from
randomly chosen bars of the same symbol. If zone trades do not beat that baseline, the
rectangles are decoration, however convincing they look on a chart.

Fills are optimistic (no slippage, no option premium dynamics), and stop-and-target in
the same bar always counts as a loss.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass

from .config import ScannerConfig
from .engine import Scanner
from .models import Bar, Direction, Zone, ZoneEvent
from .timeutil import in_session, ist_day, ist_seconds_of_day, session_close_ts

SCORE_BUCKETS = ((0, 40), (40, 55), (55, 70), (70, 101))


@dataclass(frozen=True, slots=True)
class EvalConfig:
    rr: float = 2.0
    stop_buffer_frac: float = 0.1  # of zone height, beyond the distal edge
    max_hold_min: int = 120
    exit_before_close_min: int = 5
    min_score: int = 0
    baseline_samples: int = 10
    seed: int = 1


@dataclass(frozen=True, slots=True)
class Trade:
    symbol: str
    direction: str
    score: int
    tf: int
    entry_ts: int
    entry: float
    stop: float
    target: float
    exit_ts: int
    r: float
    outcome: str  # win | loss | timeout


@dataclass(frozen=True, slots=True)
class Summary:
    label: str
    n: int
    win_rate: float
    avg_r: float
    se_r: float

    def line(self) -> str:
        if self.n == 0:
            return f"{self.label:<24} n=0"
        return (f"{self.label:<24} n={self.n:<5} win={self.win_rate * 100:5.1f}%  "
                f"avgR={self.avg_r:+.3f} ±{self.se_r:.3f}")


@dataclass(frozen=True, slots=True)
class EvalReport:
    zones: Summary
    baseline: Summary
    by_score: tuple[Summary, ...]
    by_direction: tuple[Summary, ...]
    trades: tuple[Trade, ...]

    def text(self) -> str:
        edge = self.zones.avg_r - self.baseline.avg_r
        se = math.hypot(self.zones.se_r, self.baseline.se_r)
        verdict = (
            "not enough trades to judge" if self.zones.n < 30 else
            "zone trades beat random entries" if edge > 2 * se else
            "zone trades lose to random entries" if edge < -2 * se else
            "NO measurable edge over random entries"
        )
        lines = [self.zones.line(), self.baseline.line(),
                 f"{'edge (zones - baseline)':<24} {edge:+.3f}R ±{se:.3f}  -> {verdict}", "", "By score:"]
        lines += ["  " + s.line() for s in self.by_score]
        lines += ["", "By direction:"] + ["  " + s.line() for s in self.by_direction]
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {
            "zones": asdict(self.zones), "baseline": asdict(self.baseline),
            "by_score": [asdict(s) for s in self.by_score],
            "by_direction": [asdict(s) for s in self.by_direction],
            "trades": [asdict(t) for t in self.trades],
        }


def summarize(label: str, rs: list[float]) -> Summary:
    n = len(rs)
    if n == 0:
        return Summary(label, 0, 0.0, 0.0, 0.0)
    mean = sum(rs) / n
    var = sum((r - mean) ** 2 for r in rs) / (n - 1) if n > 1 else 0.0
    wins = sum(1 for r in rs if r > 0)
    return Summary(label, n, wins / n, mean, math.sqrt(var / n))


def simulate_trade(bars: list[Bar], i: int, direction: Direction, entry: float, stop: float,
                   target: float, cfg: EvalConfig, close_min: int, check_entry_bar: bool) -> tuple[int, float, str]:
    """Walk bars from index ``i``; returns (exit_ts, r_multiple, outcome)."""
    risk = abs(entry - stop)
    bull = direction is Direction.BULL
    day = ist_day(bars[i].start)
    last_exit = session_close_ts(bars[i].start, close_min) - cfg.exit_before_close_min * 60
    exit_ts, exit_price = bars[i].end, bars[i].close
    first = i if check_entry_bar else i + 1
    for j in range(first, len(bars)):
        b = bars[j]
        held_too_long = (b.start - bars[i].start) >= cfg.max_hold_min * 60
        if j > i and (ist_day(b.start) != day or b.end > last_exit or held_too_long):
            break
        stopped = b.low <= stop if bull else b.high >= stop
        if stopped:
            return b.end, -1.0, "loss"
        hit = (b.high >= target if bull else b.low <= target) and j > i
        if hit:
            return b.end, cfg.rr, "win"
        exit_ts, exit_price = b.end, b.close
    r = (exit_price - entry) / risk if bull else (entry - exit_price) / risk
    return exit_ts, r, "timeout"


def _zone_trade(bars: list[Bar], i: int, zone: Zone, cfg: EvalConfig, close_min: int) -> Trade | None:
    bull = zone.direction is Direction.BULL
    b = bars[i]
    height = zone.top - zone.bottom
    if bull:
        entry = min(zone.top, b.open)
        stop = zone.bottom - cfg.stop_buffer_frac * height
    else:
        entry = max(zone.bottom, b.open)
        stop = zone.top + cfg.stop_buffer_frac * height
    risk = entry - stop if bull else stop - entry
    if risk <= 0:
        return None  # gapped straight through the zone
    target = entry + cfg.rr * risk if bull else entry - cfg.rr * risk
    exit_ts, r, outcome = simulate_trade(bars, i, zone.direction, entry, stop, target, cfg, close_min, True)
    return Trade(zone.symbol, zone.direction.value, zone.score, zone.tf, b.start, entry, stop, target,
                 exit_ts, r, outcome)


def _baseline_rs(bars: list[Bar], candidates: list[int], trade: Trade, cfg: EvalConfig,
                 rng: random.Random, close_min: int) -> list[float]:
    """Same trade from random bars at the same time of day (so time-to-close and the
    intraday volatility profile match), entering at that bar's close."""
    direction = Direction(trade.direction)
    risk_frac = abs(trade.entry - trade.stop) / trade.entry
    pool = candidates or list(range(len(bars)))
    rs = []
    for _ in range(cfg.baseline_samples):
        j = rng.choice(pool)
        entry = bars[j].close
        risk = entry * risk_frac
        bull = direction is Direction.BULL
        stop = entry - risk if bull else entry + risk
        target = entry + cfg.rr * risk if bull else entry - cfg.rr * risk
        _, r, _ = simulate_trade(bars, j, direction, entry, stop, target, cfg, close_min, False)
        rs.append(r)
    return rs


def _index_by_minute(by_symbol: dict[str, list[Bar]]) -> dict[str, dict[int, list[int]]]:
    out: dict[str, dict[int, list[int]]] = {}
    for symbol, bars in by_symbol.items():
        table: dict[int, list[int]] = defaultdict(list)
        for idx, bar in enumerate(bars):
            table[ist_seconds_of_day(bar.start)].append(idx)
        out[symbol] = table
    return out


def evaluate(bars: Iterable[Bar], symbols: list[str], scanner_cfg: ScannerConfig | None = None,
             cfg: EvalConfig | None = None) -> EvalReport:
    cfg = cfg or EvalConfig()
    scanner = Scanner(symbols, scanner_cfg or ScannerConfig())
    close_min = scanner.cfg.session_close_min
    by_symbol: dict[str, list[Bar]] = defaultdict(list)
    touches: list[tuple[str, int, Zone]] = []
    session = (scanner.cfg.session_open_min, scanner.cfg.session_close_min)
    for bar in sorted(bars, key=lambda b: (b.start, b.symbol)):
        if not in_session(bar.start, *session):
            continue
        by_symbol[bar.symbol].append(bar)
        for ev in scanner.handle(bar):
            if isinstance(ev, ZoneEvent) and ev.kind == "touched" and ev.zone.touches == 1:
                touches.append((bar.symbol, len(by_symbol[bar.symbol]) - 1, ev.zone))
    rng = random.Random(cfg.seed)
    by_minute = _index_by_minute(by_symbol)
    trades: list[Trade] = []
    baseline: list[float] = []
    for symbol, i, zone in touches:
        if zone.score < cfg.min_score:
            continue
        sym_bars = by_symbol[symbol]
        trade = _zone_trade(sym_bars, i, zone, cfg, close_min)
        if trade is None:
            continue
        trades.append(trade)
        candidates = by_minute[symbol].get(ist_seconds_of_day(sym_bars[i].start), [])
        baseline += _baseline_rs(sym_bars, candidates, trade, cfg, rng, close_min)
    by_score = tuple(
        summarize(f"score {lo}-{min(hi, 100)}", [t.r for t in trades if lo <= t.score < hi])
        for lo, hi in SCORE_BUCKETS
    )
    by_direction = tuple(
        summarize(name, [t.r for t in trades if t.direction == name]) for name in ("bull", "bear")
    )
    return EvalReport(summarize("zone first touches", [t.r for t in trades]),
                      summarize("random entries (same R)", baseline), by_score, by_direction, tuple(trades))
