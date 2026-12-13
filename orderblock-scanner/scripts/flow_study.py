"""Does the Flow tab's "active" flag say anything about the next 30 minutes? (0.9.0; the README's "Flow")

Active = relative volume above 1.5 (today's volume so far over the median of the last five sessions'
volume by the same minute) and |delta| above 0.25 (buy minus sell over all volume today, split by close
location, as the app does for bars without ticks: ``obscan.bars.estimate_split``). Both thresholds came
with the design brief, not from data.

Held-out stocks (never used to design the zone rules), two years. Checkpoints every 30 minutes from
10:00 to 14:30, so no two windows of one stock-day overlap. Outcome: the stock's return over the next
30 minutes in the direction of its delta, gross, in basis points. Standard errors are clustered by day
(stocks move together on a day).

Inputs: one folder per year of one-minute bars, one CSV per stock as ``obscan fetch`` writes them (the
held-out stocks of docs/forward-test-protocol.md, "Reproducing the evidence"). Run with ``python -I``
(the inputs are downloads):

    python -I scripts/flow_study.py heldout oot/heldout

Result (2025-12-01 to 2026-12-11, then 2024-12-02 to 2025-11-28, 102 stocks): active did +0.37 bp
(SE 0.73, 5,188 checkpoints on 252 days) and -0.02 bp (SE 0.68, 5,325 on 243 days); active minus not
active +0.37 bp (SE 0.69) and -0.37 bp (SE 0.63). No direction, and a round trip costs several bp.
"""

from __future__ import annotations

import csv
import math
import sys
from collections import defaultdict, deque
from pathlib import Path
from statistics import median

OPEN_MIN = 9 * 60 + 15
CHECKS = [10 * 60 + 30 * i for i in range(10)]  # 10:00 .. 14:30
HORIZON = 30
BASELINE, MIN_BASE = 5, 3
ACTIVE_RVOL, ACTIVE_DELTA = 1.5, 0.25


def split(o: float, h: float, lo: float, c: float, v: float) -> float:
    """Buy minus sell volume by close location (obscan.bars.estimate_split)."""
    if v <= 0:
        return 0.0
    rng = h - lo
    if rng <= 0:
        return 0.0
    clv = ((c - lo) - (h - c)) / rng
    return v * clv


def days_of(path: Path):
    """Yield (day, {minute_of_day: (close, volume, net)}) in date order."""
    current, rows = None, {}
    with path.open(newline="") as fh:
        for r in csv.DictReader(fh):
            stamp = r["timestamp"]
            day, hh, mm = stamp[:10], int(stamp[11:13]), int(stamp[14:16])
            if day != current:
                if current is not None:
                    yield current, rows
                current, rows = day, {}
            o, h, lo, c = float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"])
            v = float(r["volume"] or 0)
            rows[hh * 60 + mm] = (c, v, split(o, h, lo, c, v))
    if current is not None:
        yield current, rows


SESSION = 15 * 60 + 30 - OPEN_MIN


def prefix(rows: dict) -> list[tuple[float, float, float | None]]:
    """For each minute offset i: volume, net and last close over bars that started before 09:15 + i."""
    out = [(0.0, 0.0, None)]
    vol = net = 0.0
    last = None
    for m in range(OPEN_MIN, OPEN_MIN + SESSION):
        bar = rows.get(m)
        if bar is not None:
            last = bar[0]
            vol += bar[1]
            net += bar[2]
        out.append((vol, net, last))
    return out


def study(folder: Path) -> list[tuple[str, bool, float, float, float]]:
    out = []
    for path in sorted(folder.glob("*.csv")):
        past: deque[dict[int, float]] = deque(maxlen=BASELINE)
        for day, rows in days_of(path):
            pre = prefix(rows)
            cum = {t: pre[t - OPEN_MIN][0] for t in CHECKS}
            if len(past) >= MIN_BASE:
                for t in CHECKS:
                    vol, net, price = pre[t - OPEN_MIN]
                    later = pre[t + HORIZON - OPEN_MIN][2]
                    base = median(p[t] for p in past)
                    if not price or not later or vol <= 0 or base <= 0 or net == 0:
                        continue
                    rvol, delta = vol / base, net / vol
                    signed = (later - price) / price * 1e4 * (1 if delta > 0 else -1)
                    active = rvol > ACTIVE_RVOL and abs(delta) > ACTIVE_DELTA
                    out.append((day, active, signed, rvol, delta))
            past.append(cum)
    return out


def clustered(xs: list[tuple[str, float]]) -> tuple[int, int, float, float]:
    """(n, days, mean, SE clustered by day)."""
    n = len(xs)
    if n < 2:
        return n, 0, float("nan"), float("nan")
    mean = sum(x for _, x in xs) / n
    by_day: dict[str, float] = defaultdict(float)
    for day, x in xs:
        by_day[day] += x - mean
    se = math.sqrt(sum(u * u for u in by_day.values())) / n
    return n, len(by_day), mean, se


def diff(a: list[tuple[str, float]], b: list[tuple[str, float]]) -> tuple[float, float]:
    """Mean of a minus mean of b, with a day-clustered SE of the difference."""
    ma, mb = sum(x for _, x in a) / len(a), sum(x for _, x in b) / len(b)
    u: dict[str, float] = defaultdict(float)
    for day, x in a:
        u[day] += (x - ma) / len(a)
    for day, x in b:
        u[day] -= (x - mb) / len(b)
    return ma - mb, math.sqrt(sum(v * v for v in u.values()))


def report(name: str, rows: list[tuple[str, bool, float, float, float]]) -> None:
    groups = {
        "all checkpoints": [(d, s) for d, _, s, _, _ in rows],
        "active (rvol>1.5 and |delta|>0.25)": [(d, s) for d, a, s, _, _ in rows if a],
        "not active": [(d, s) for d, a, s, _, _ in rows if not a],
        "rvol>1.5 only": [(d, s) for d, _, s, r, _ in rows if r > ACTIVE_RVOL],
        "|delta|>0.25 only": [(d, s) for d, _, s, _, x in rows if abs(x) > ACTIVE_DELTA],
        "rvol>3 and |delta|>0.25": [(d, s) for d, _, s, r, x in rows if r > 3 and abs(x) > ACTIVE_DELTA],
    }
    print(f"\n== {name}: {len(rows):,} checkpoints, {len({r[0] for r in rows})} days ==")
    print(f"{'group':38} {'n':>8} {'days':>5} {'mean bp':>8} {'SE':>6} {'t':>6} {'share>0':>8}")
    for label, xs in groups.items():
        n, days, mean, se = clustered(xs)
        pos = sum(1 for _, x in xs if x > 0) / n if n else float("nan")
        t = mean / se if se else float("nan")
        print(f"{label:38} {n:>8,} {days:>5} {mean:>8.2f} {se:>6.2f} {t:>6.2f} {pos:>8.3f}")
    d, se = diff(groups["active (rvol>1.5 and |delta|>0.25)"], groups["not active"])
    print(f"active minus not active: {d:+.2f} bp (SE {se:.2f}, t {d / se:.2f})")


def main() -> None:
    for arg in sys.argv[1:]:
        report(arg, study(Path(arg)))


if __name__ == "__main__":
    main()
