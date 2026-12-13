"""How loud each alert is, and which channels hear it.

Tiers are plain rules over facts the backtest measured, not a weighted score (the zone score
does not rank trades: see the README's backtest section):

* critical - a grade-A plan's entry zone was touched. Grade A is the only setup that kept a
  positive result with live timing on 102 stocks it was not designed on (before costs).
* high - the zone behind a grade-A plan broke (that plan is stopped out); a major liquidity
  sweep or a PDH/PDL breakout on an index (market context for index options, not a tested signal).
* medium - a grade-B plan touch (no measurable edge out of sample); a major sweep or breakout on
  a stock that weighs at least ``HEAVY_SHARE`` of an index; a CHoCH on an index.
* low - everything else the alert list shows: grade-C plans, touches the card is not trading,
  new zones, BOS, minor sweeps, and any zone event on an index (zone trades lost money there).

Every channel (phone or desktop notifications, Telegram) has its own ``Router`` with the user's
level, core and muted symbols, a per-symbol cooldown, duplicate suppression and an hourly cap.
A critical alert skips the cooldown and the cap, but not a mute. Alerts held back by the
cooldown or the cap are kept for the digest; every decision carries its reason, so the app can
say why something did not buzz.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .drivers import weights_of
from .sectors import is_index

LEVELS = ("low", "medium", "high", "critical")
RANK = {name: i for i, name in enumerate(LEVELS)}
HEAVY_SHARE = 0.05       # a stock at 5%+ of any index moves it enough to matter on its own
MAJOR_SOURCES = ("PDH", "PDL", "EQH", "EQL", "ORH", "ORL")
DEDUPE_SEC = 300
HOUR_SEC = 3600
HELD_MAX = 200
PLAN_TIER = {"A": "critical", "B": "medium", "C": "low"}
PLAN_WHY = {"A": "the only grade with an edge out of sample", "B": "no measured edge out of sample",
            "C": "no measured edge"}


def heavyweight(symbol: str) -> tuple[str, float] | None:
    """The index ``symbol`` weighs most in, if it is at least ``HEAVY_SHARE`` of it."""
    weights = weights_of(symbol)
    if weights and weights[0][1] >= HEAVY_SHARE:
        return weights[0]
    return None


class Classifier:
    """Adds ``tier`` and ``why`` to an alert. Remembers which zones carried a plan today, so a
    later break of one of them is reported as a stopped-out plan."""

    def __init__(self) -> None:
        self._planned: dict[str, str] = {}  # zone id -> grade of the plan it carried

    def tag(self, alert: dict[str, Any]) -> dict[str, Any]:
        tier, why = self._rule(alert)
        if alert.get("plan") and alert.get("zone_id"):
            self._planned[str(alert["zone_id"])] = str(alert.get("grade", ""))
        return {**alert, "tier": tier, "why": why}

    def _rule(self, alert: dict[str, Any]) -> tuple[str, str]:
        kind = str(alert.get("kind", ""))
        symbol = str(alert.get("symbol", ""))
        index = is_index(symbol)
        heavy = heavyweight(symbol)
        if kind.startswith("zone_") and index:
            return "low", "zone trades lost money on indices in the backtest"
        if kind == "zone_touched":
            grade = alert.get("grade")
            if alert.get("plan") and grade in PLAN_TIER:
                return PLAN_TIER[str(grade)], f"grade {grade} plan touched its entry zone ({PLAN_WHY[str(grade)]})"
            return "low", "a zone the card is not trading"
        if kind == "zone_broken":
            grade = self._planned.pop(str(alert.get("zone_id", "")), None)
            if grade is not None:
                tier = "high" if grade == "A" else "low"
                return tier, f"the zone behind today's grade {grade} plan broke: that plan is stopped out"
            return "low", "a zone without a plan broke"
        if kind in ("sweep", "breakout"):
            major = kind == "breakout" or alert.get("severity") == "high"
            if not major:
                return "low", "minor sweep"
            what = "PDH/PDL breakout" if kind == "breakout" else "major liquidity sweep"
            if index:
                return "high", f"{what} on an index (context, not a tested signal)"
            if heavy is not None:
                return "medium", f"{what} on a heavyweight ({heavy[1] * 100:.0f}% of {heavy[0]})"
            return "low", what
        if kind == "CHoCH" and index:
            return "medium", "change of character on an index"
        return "low", "context only"


@dataclass(frozen=True)
class NotifyPrefs:
    level: str = "high"
    core: frozenset[str] = frozenset()
    muted: frozenset[str] = frozenset()
    cooldown_min: int = 5
    max_per_hour: int = 10

    def __post_init__(self) -> None:
        if self.level not in RANK:
            raise ValueError(f"level must be one of {LEVELS}")
        if self.cooldown_min < 0 or self.max_per_hour < 1:
            raise ValueError("cooldown must be 0+ minutes and the hourly cap at least 1")


@dataclass(frozen=True)
class Decision:
    send: bool
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {"send": self.send, "reason": self.reason}


@dataclass
class Router:
    """One channel's gate. Times are exchange seconds taken from the alerts themselves, so the
    same rules hold in replays and tests."""

    prefs: NotifyPrefs = field(default_factory=NotifyPrefs)
    snoozed: dict[str, int] = field(default_factory=dict)   # symbol -> until (epoch seconds)
    held: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=HELD_MAX))
    _sent: deque[int] = field(default_factory=deque)        # send times in the last hour
    _last_by_symbol: dict[str, int] = field(default_factory=dict)
    _seen: dict[tuple[str, str, str], int] = field(default_factory=dict)

    def effective_tier(self, alert: dict[str, Any]) -> str:
        tier = str(alert.get("tier", "low"))
        if alert.get("symbol") in self.prefs.core and RANK[tier] < RANK["high"]:
            return LEVELS[RANK[tier] + 1]  # core symbols are one step louder, never critical
        return tier

    def decide(self, alert: dict[str, Any]) -> Decision:
        now = int(alert.get("ts", 0))
        symbol = str(alert.get("symbol", ""))
        tier = self.effective_tier(alert)
        if RANK[tier] < RANK[self.prefs.level]:
            return Decision(False, f"{tier} is below your level ({self.prefs.level} and up)")
        if symbol in self.prefs.muted:
            return Decision(False, f"{symbol} is muted in Settings")
        if self.snoozed.get(symbol, 0) > now:
            return Decision(False, f"{symbol} is snoozed")
        # One zone, or one price level, is one event: the same opening-range level swept on the 5m and the
        # 15m chart must not buzz twice.
        key = (symbol, str(alert.get("kind", "")), str(alert.get("zone_id") or alert.get("level") or ""))
        if now - self._seen.get(key, -DEDUPE_SEC - 1) <= DEDUPE_SEC:
            return Decision(False, "duplicate of an alert sent minutes ago")
        while self._sent and now - self._sent[0] >= HOUR_SEC:
            self._sent.popleft()
        if tier != "critical":
            last = self._last_by_symbol.get(symbol)
            if last is not None and now - last < self.prefs.cooldown_min * 60:
                self.held.append(alert)
                return Decision(False, f"cooldown: {symbol} buzzed {max(1, (now - last) // 60)} min ago")
            if len(self._sent) >= self.prefs.max_per_hour:
                self.held.append(alert)
                return Decision(False, f"hourly cap of {self.prefs.max_per_hour} reached")
        self._sent.append(now)
        self._last_by_symbol[symbol] = now
        self._seen[key] = now
        return Decision(True, f"{tier}: {alert.get('why', '')}".rstrip(": "))

    def snooze(self, symbol: str, until: int) -> None:
        self.snoozed[symbol] = until

    def set_level(self, level: str) -> None:
        self.prefs = NotifyPrefs(level, self.prefs.core, self.prefs.muted, self.prefs.cooldown_min,
                                 self.prefs.max_per_hour)

    def take_held(self) -> list[dict[str, Any]]:
        items = list(self.held)
        self.held.clear()
        return items


def digest(alerts: list[dict[str, Any]], limit: int = 8) -> str:
    """A short summary of alerts that were held back, loudest first."""
    if not alerts:
        return "Nothing was held back."
    ordered = sorted(alerts, key=lambda a: (-RANK.get(str(a.get("tier", "low")), 0), -int(a.get("ts", 0))))
    counts: dict[str, int] = {}
    for a in alerts:
        counts[str(a.get("tier", "low"))] = counts.get(str(a.get("tier", "low")), 0) + 1
    head = ", ".join(f"{counts[t]} {t}" for t in reversed(LEVELS) if t in counts)
    lines = [f"Held back: {head}"]
    for a in ordered[:limit]:
        lines.append(f"{a.get('time', '')} {a.get('symbol', '')} [{a.get('tier', 'low')}] {a.get('text', '')}")
    if len(ordered) > limit:
        lines.append(f"... and {len(ordered) - limit} more")
    return "\n".join(lines)
