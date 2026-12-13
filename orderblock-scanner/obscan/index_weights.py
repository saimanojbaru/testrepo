"""Which stocks make up each index, and by how much, estimated from 1-minute data.

An index level is a fixed-share basket: ``I = sum(k_i * P_i)`` where ``k_i`` (free-float shares over the
divisor) only changes at a rebalance or a corporate action. Between those, the index's point change is
``sum(k_i * dP_i)`` exactly, so regressing index point changes on member price changes over a few weeks
recovers every ``k_i`` (non-negative least squares). The fit's R-squared says how complete the member
list is: near 1 when every member is among the candidates, lower when one is missing.

Two details matter on real NSE/BSE data. The index's last two bars of the day carry the official
closing value, which the exchanges average over the last 30 minutes, so they are left out. And prices
are sampled every 15 minutes: one-minute changes mix in timing noise between the index print and each
stock's last trade, which the fit would otherwise explain with unrelated stocks.

Why estimate instead of typing in published weights: the brokers' APIs don't carry index weights, the
exchanges publish them in monthly factsheets, and membership changes every March and September (BSE in
June and December). Running ``obscan weights`` on fresh data after a rebalance refreshes the table in
``index_members.py``. Pure Python on purpose: it runs wherever obscan runs.
"""

from __future__ import annotations

import math
import operator
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from .models import Bar
from .timeutil import ist_day, ist_seconds_of_day

STEP_MIN = 15                  # sample prices every 15 minutes from the open
LAST_CLEAN_MIN = 15 * 60 + 27  # IST minute of the last bar before the official-close bars
MIN_SHARE = 0.002              # below 0.2% of the index after the fit: noise, not a member
MAX_ACTIVE_STEPS = 2000


@dataclass(frozen=True, slots=True)
class Fit:
    index: str
    k: dict[str, float]        # index points per rupee of each member's price
    shares: dict[str, float]   # each member's weight at the end of the window (k_i * P_i / I)
    r2: float
    samples: int
    level: float               # index level at the end of the window
    first_day: int
    last_day: int


def _closes(bars: Iterable[Bar]) -> dict[str, dict[int, float]]:
    out: dict[str, dict[int, float]] = {}
    for b in bars:
        if b.tf == 1:
            out.setdefault(b.symbol, {})[b.start] = b.close
    return out


def _sample_times(index: dict[int, float], days: set[int]) -> list[list[int]]:
    """Per day: the index's bar times every STEP_MIN minutes from the open, before the closing bars."""
    by_day: dict[int, list[int]] = {}
    for t in sorted(index):
        day = ist_day(t)
        if day in days and ist_seconds_of_day(t) // 60 <= LAST_CLEAN_MIN:
            by_day.setdefault(day, []).append(t)
    return [times[::STEP_MIN] for _, times in sorted(by_day.items())]


def _changes(index: dict[int, float], members: dict[str, dict[int, float]], days: set[int]
             ) -> tuple[list[float], list[list[float]], list[str]]:
    """Index and member price changes between consecutive samples of each day (none overnight)."""
    names = sorted(members)
    ys: list[float] = []
    cols: list[list[float]] = [[] for _ in names]
    for times in _sample_times(index, days):
        for a, b in zip(times, times[1:], strict=False):
            pa = [members[n].get(a) for n in names]
            pb = [members[n].get(b) for n in names]
            if any(p is None for p in pa) or any(p is None for p in pb):
                continue
            ys.append(index[b] - index[a])
            for col, x0, x1 in zip(cols, pa, pb, strict=True):
                col.append(x1 - x0)  # type: ignore[operator]
    return ys, cols, names


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """Solve a small symmetric positive-definite system by Gaussian elimination with pivoting."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        if abs(m[c][c]) < 1e-300:
            raise ArithmeticError("singular system")
        for r in range(c + 1, n):
            f = m[r][c] / m[c][c]
            if f:
                m[r] = [x - f * y for x, y in zip(m[r], m[c], strict=True)]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (m[r][n] - sum(m[r][j] * x[j] for j in range(r + 1, n))) / m[r][r]
    return x


def nnls(gram: list[list[float]], rhs: list[float]) -> list[float]:
    """Non-negative least squares on the normal equations (Lawson-Hanson active set)."""
    n = len(rhs)
    x = [0.0] * n
    active: list[int] = []
    scale = max((abs(v) for v in rhs), default=0.0) or 1.0
    for _ in range(MAX_ACTIVE_STEPS):
        w = [rhs[i] - math.fsum(gram[i][j] * x[j] for j in active) for i in range(n)]
        free = [i for i in range(n) if i not in active and gram[i][i] > 0]
        if not free:
            break
        j = max(free, key=lambda i: w[i])
        if w[j] <= 1e-12 * scale:
            break
        active.append(j)
        while active:
            z = _solve([[gram[r][c] for c in active] for r in active], [rhs[r] for r in active])
            if all(v > 0 for v in z):
                for i, v in zip(active, z, strict=True):
                    x[i] = v
                break
            # step back toward the last feasible point until one more variable reaches zero
            alpha = min(x[i] / (x[i] - v) for i, v in zip(active, z, strict=True) if v <= 0)
            for i, v in zip(active, z, strict=True):
                x[i] += alpha * (v - x[i])
            for i in active:
                if x[i] <= 1e-12:
                    x[i] = 0.0
            active = [i for i in active if x[i] > 0]
    return x


def _fit(ys: list[float], cols: list[list[float]]) -> tuple[list[float], float]:
    n = len(cols)
    gram = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i, n):
            gram[i][j] = gram[j][i] = math.fsum(map(operator.mul, cols[i], cols[j]))
    rhs = [math.fsum(map(operator.mul, col, ys)) for col in cols]
    k = nnls(gram, rhs)
    used = [i for i in range(n) if k[i]]
    fitted = [math.fsum(k[i] * cols[i][t] for i in used) for t in range(len(ys))]
    mean = math.fsum(ys) / len(ys)
    sst = math.fsum((y - mean) ** 2 for y in ys)
    sse = math.fsum((y - f) ** 2 for y, f in zip(ys, fitted, strict=True))
    return k, (1 - sse / sst) if sst > 0 else 0.0


def _fit_window(index: dict[int, float], members: dict[str, dict[int, float]], window: set[int], end_t: int,
                level: float, label: str) -> tuple[dict[str, float], dict[str, float], float, int]:
    """Fit one window, dropping candidates that carry under MIN_SHARE and refitting until none do."""
    while True:
        ys, cols, names = _changes(index, members, window)
        if len(ys) < 2 * len(names):
            raise ValueError(f"{label}: {len(ys)} samples is too little data for {len(names)} candidates")
        k, r2 = _fit(ys, cols)
        price = {n: members[n][max(t for t in members[n] if t <= end_t)] for n in names}
        shares = {n: k[i] * price[n] / level for i, n in enumerate(names)}
        weak = {n for n in names if shares[n] < MIN_SHARE}
        if not weak:
            return {n: k[i] for i, n in enumerate(names)}, shares, r2, len(ys)
        members = {n: members[n] for n in names if n not in weak}
        if not members:
            raise ValueError(f"{label}: no candidate carries any weight")


def estimate(index: str, bars: Iterable[Bar], candidates: Iterable[str], last_days: int = 40) -> Fit:
    """Members and weights of ``index`` from its 1-minute bars and its candidate members' bars.

    Uses the last ``last_days`` sessions (keep them after the latest rebalance). A member must show up
    in separate fits of both halves of the window: timing noise between an index print and the stocks'
    trades (worst on BSE indices priced from NSE data) makes a different few non-members look useful in
    each half, while real members appear in both. Then the survivors are fitted on the whole window.
    """
    closes = _closes(bars)
    if index not in closes:
        raise ValueError(f"no 1-minute bars for {index}")
    members = {c: closes[c] for c in candidates if c in closes and c != index}
    if not members:
        raise ValueError(f"no bars for any candidate member of {index}")
    days = sorted({ist_day(t) for t in closes[index]})[-last_days:]
    end_t = max(t for t in closes[index] if ist_day(t) in set(days))
    level = closes[index][end_t]
    half = len(days) // 2
    try:
        first = _fit_window(closes[index], members, set(days[:half]), end_t, level, index)
        second = _fit_window(closes[index], members, set(days[half:]), end_t, level, index)
        members = {n: members[n] for n in first[0] if n in second[0]} or members
    except ValueError:
        pass  # too little data to split: fit the whole window once
    k, shares, r2, samples = _fit_window(closes[index], members, set(days), end_t, level, index)
    return Fit(index, k, shares, r2, samples, level, days[0], days[-1])


def render(fits: list[Fit]) -> str:
    """Source for ``index_members.py``: the fitted baskets, heaviest member first."""
    last = max(f.last_day for f in fits)
    first = min(f.first_day for f in fits)
    lines = [
        '"""Index baskets fitted by ``obscan weights`` from 1-minute data. Generated: do not edit by hand.',
        "",
        f"Sessions {_iso(first)} to {_iso(last)}. Refresh after each rebalance (NSE: March and September;",
        "BSE: June and December) by fetching fresh data for the indices and all F&O stocks, then running",
        "``obscan weights``. Each index: (R-squared of the fit on 15-minute changes, index level at the end",
        "of the window, members); each member: (symbol, index points per rupee of its price, weight in the",
        "index at the end of the window).",
        '"""',
        "",
        f'FITTED = "{_iso(last)}"',
        "BASKETS: dict[str, tuple[float, float, tuple[tuple[str, float, float], ...]]] = {",
    ]
    for f in fits:
        lines.append(f'    "{f.index}": ({f.r2:.4f}, {f.level:.2f}, (')
        for symbol, share in sorted(f.shares.items(), key=lambda x: -x[1]):
            lines.append(f'        ("{symbol}", {f.k[symbol]:.6g}, {share:.4f}),')
        lines.append("    )),")
    lines.append("}")
    return "\n".join(lines) + "\n"


def _iso(day: int) -> str:
    return (date(1970, 1, 1) + timedelta(days=day)).isoformat()
