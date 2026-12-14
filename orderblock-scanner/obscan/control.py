"""The random-entry control, kept live: each plan alert's trade taken at the same minute on past sessions.

``obscan evaluate`` set every zone touch against the same trade (same stock and direction, the stop the same
share of the price, the 2R target, the 120-minute limit, out five minutes before the close) entered at the
close of random bars at the same time of day. The live control uses every past session it holds - the
warm-up's five or so, and each day the app has run since it started - at that same minute, instead of ten
random draws, so it is reproducible. The walk is the evaluator's own ``simulate_trade``.

Nothing here feeds an alert, a tier or the forward test: the runtime hands it 1-minute bars and, after a plan
alert has been delivered, asks for the ``control`` row the journal keeps beside the trade.
"""

from __future__ import annotations

import math
from array import array
from typing import Any

from .evaluate import EvalConfig, simulate_trade
from .models import Bar, Direction
from .timeutil import day_start_utc, ist_day, ist_seconds_of_day

MAX_DAYS = 10  # past sessions kept per stock (about 4.5 KB a stock a day)
_NAN = float("nan")
_FIELDS = 3    # high, low, close per minute


class ControlBook:
    """Compact 1-minute highs, lows and closes per stock and session, and the control trade on them."""

    def __init__(self, open_min: int, close_min: int, max_days: int = MAX_DAYS,
                 cfg: EvalConfig | None = None) -> None:
        self.open_min = open_min
        self.close_min = close_min
        self.minutes = close_min - open_min
        self.max_days = max_days
        self.cfg = cfg or EvalConfig()
        self._days: dict[str, dict[int, array]] = {}

    def on_bar(self, bar: Bar) -> None:
        if bar.tf != 1:
            return
        i = ist_seconds_of_day(bar.start) // 60 - self.open_min
        if not 0 <= i < self.minutes:
            return  # pre-open and post-close prints are not part of the session
        days = self._days.setdefault(bar.symbol, {})
        day = ist_day(bar.start)
        row = days.get(day)
        if row is None:
            row = array("d", [_NAN]) * (_FIELDS * self.minutes)
            days[day] = row
            while len(days) > self.max_days + 1:  # the past sessions kept, plus today
                del days[min(days)]
        row[_FIELDS * i:_FIELDS * i + _FIELDS] = array("d", (bar.high, bar.low, bar.close))

    def sessions(self, symbol: str) -> list[int]:
        return sorted(self._days.get(symbol, {}))

    def control(self, alert: dict[str, Any]) -> dict[str, Any] | None:
        """The alert's trade at the same minute on each past session held: R per session and the mean.

        The alert's time is the close of the 1-minute bar that touched, so the control enters at the close of
        the bar that started a minute earlier on each past day, as the evaluator did."""
        entry, stop = alert.get("entry"), alert.get("stop")
        if entry is None or stop is None or float(entry) <= 0 or alert.get("direction") not in ("bull", "bear"):
            return None
        risk_frac = abs(float(entry) - float(stop)) / float(entry)
        if risk_frac <= 0:
            return None
        symbol, ts = str(alert["symbol"]), int(alert["ts"])
        direction = Direction(str(alert["direction"]))
        minute = ist_seconds_of_day(ts - 60) // 60 - self.open_min
        today = ist_day(ts)
        rs: list[float] = []
        days: list[int] = []
        for day in sorted((d for d in self._days.get(symbol, {}) if d < today), reverse=True):
            r = self._trade(symbol, day, minute, direction, risk_frac)
            if r is not None:
                rs.append(round(r, 3))
                days.append(day)
        return {"alert_ts": ts, "symbol": symbol, "direction": direction.value, "grade": alert.get("grade"),
                "risk_frac": round(risk_frac, 6), "n": len(rs), "rs": rs, "days": days,
                "mean_r": round(sum(rs) / len(rs), 4) if rs else None, "practice": bool(alert.get("practice"))}

    def _trade(self, symbol: str, day: int, i: int, direction: Direction, risk_frac: float) -> float | None:
        row = self._days[symbol][day]
        if not 0 <= i < self.minutes or math.isnan(row[_FIELDS * i + 2]):
            return None  # no bar at that minute that day
        bars = self._bars(symbol, day, row, i)
        entry = bars[0].close
        risk = entry * risk_frac
        bull = direction is Direction.BULL
        stop = entry - risk if bull else entry + risk
        target = entry + self.cfg.rr * risk if bull else entry - self.cfg.rr * risk
        _, r, _ = simulate_trade(bars, 0, direction, entry, stop, target, self.cfg, self.close_min, False)
        return r

    def _bars(self, symbol: str, day: int, row: array, i: int) -> list[Bar]:
        """The bars from minute ``i`` to the end of the longest hold (the walk stops itself before then)."""
        base = day_start_utc(day) + self.open_min * 60
        out = []
        for k in range(i, min(self.minutes, i + self.cfg.max_hold_min + 1)):
            close = row[_FIELDS * k + 2]
            if math.isnan(close):
                continue
            out.append(Bar(symbol, base + k * 60, 1, close, row[_FIELDS * k], row[_FIELDS * k + 1], close))
        return out
