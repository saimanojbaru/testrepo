"""How loud each alert is, and which channels hear it.

Tiers are plain rules over facts the backtest measured, not a weighted score (the zone score
does not rank trades: see the README's backtest section):

* critical - a grade-A plan touched its entry zone before 15:00 **and** the estimated edge after
  costs for the instrument you trade (``costs.after_costs``: the measured +0.15R less this plan's
  costs in R) is more than ``CRITICAL_MARGIN_R``: one standard error of the measured edge, and never
  less than 0.03R, so a plan whose estimate is within the margin of error of zero does not buzz as
  critical. That needs a wide stop: costs are a fixed number of basis points, so the narrower the
  stop, the more R they take. With options, the contract must also not be thin and its implied
  volatility must be below ``OPTION_IV_CEILING``: in the replay, at 30% even a 0.5% spread lost
  money and the break-even sat near 25% at that spread (time decay grows with volatility, and the
  cost row does not price it). Grade A is the only grade whose edge before costs is clearly above
  the others on data it was not designed on.
* high - a grade-A plan touch whose costs eat the edge or leave less than the margin (the usual
  case: the alert says by how much), whose option is thin or above the volatility ceiling, or that
  fires after 15:00 (those trades lasted a median 6 minutes before the square-off);
  the zone behind a grade-A plan broke (that plan is stopped out); a major liquidity sweep or a
  PDH/PDL breakout on an index (context for index options, not a tested signal).
* medium - a major sweep or breakout on a stock that weighs at least ``HEAVY_SHARE`` of an index;
  a change of character on an index.
* low - everything else the list shows: grade-B and grade-C plan touches (about +0.05R before
  costs, a fraction of any instrument's costs), touches the card is not trading, new zones, BOS,
  minor sweeps, and any zone event on an index (zone trades lost money there).

Every channel (phone or desktop notifications, Telegram) has its own ``Router`` with the user's
level (optionally different in set time windows), core and muted symbols, a per-symbol cooldown,
duplicate suppression, an hourly cap and a separate, smaller cap for critical alerts. Alerts held
back by a cooldown or a cap go to the digest, which is sent every ``digest_min`` minutes (or only
on request when that is 0). Every decision carries its reason, so the app can say why something
did not buzz.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Any

from .drivers import weights_of
from .evidence import EDGE_MARGIN_R, LATE_MIN
from .sectors import is_index
from .timeutil import ist_seconds_of_day

LEVELS = ("low", "medium", "high", "critical")
WINDOW_LEVELS = (*LEVELS, "off")   # "off" in a window: nothing buzzes then
RANK = {name: i for i, name in enumerate(WINDOW_LEVELS)}
HEAVY_SHARE = 0.05       # a stock at 5%+ of any index moves it enough to matter on its own
# The estimate must clear one standard error of the edge, and never less than 0.03R (the same line the
# card's after-costs badge uses).
CRITICAL_MARGIN_R = EDGE_MARGIN_R
OPTION_IV_CEILING = 25.0  # implied volatility, %: at or above it no option plan is critical
MAJOR_SOURCES = ("PDH", "PDL", "EQH", "EQL", "ORH", "ORL")
DEDUPE_SEC = 300
HOUR_SEC = 3600
HELD_MAX = 200
DIGEST_CHOICES = (0, 15, 30, 60)
PLAN_WHY = {"B": "grade B plan touched its zone (about +0.05R before costs: far below costs)",
            "C": "grade C plan touched its zone (about +0.04R before costs: far below costs)"}
_WINDOW = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s+([a-z]+)\s*$")


def heavyweight(symbol: str) -> tuple[str, float] | None:
    """The index ``symbol`` weighs most in, if it is at least ``HEAVY_SHARE`` of it."""
    weights = weights_of(symbol)
    if weights and weights[0][1] >= HEAVY_SHARE:
        return weights[0]
    return None


class Classifier:
    """Adds ``tier`` and ``why`` to an alert. Remembers which zones carried a plan today, so a
    later break of one of them is reported as a stopped-out plan."""

    def __init__(self, instrument: str = "options") -> None:
        self.instrument = instrument
        self._planned: dict[str, str] = {}  # zone id -> grade of the plan it carried

    def tag(self, alert: dict[str, Any]) -> dict[str, Any]:
        tier, why = self._rule(alert)
        if alert.get("plan") and alert.get("zone_id"):
            self._planned[str(alert["zone_id"])] = str(alert.get("grade", ""))
        return {**alert, "tier": tier, "why": why}

    def _grade_a(self, alert: dict[str, Any]) -> tuple[str, str]:
        if ist_seconds_of_day(int(alert.get("ts", 0))) // 60 >= LATE_MIN:
            return "high", ("grade A plan touched its zone after 15:00: such trades lasted a median "
                            "6 minutes before the square-off")
        option = alert.get("option") or {}
        if self.instrument == "options":
            if option.get("liquidity") == "thin":
                return "high", f"grade A plan touched its zone, but its option is thin ({option.get('liquidity_why')})"
            iv = option.get("iv")
            if iv is not None and float(iv) >= OPTION_IV_CEILING:
                return "high", (f"grade A plan touched its zone, but its option's implied volatility is "
                                f"{float(iv):.0f}% (in the replay, {OPTION_IV_CEILING:.0f}% and up broke even at best)")
        row = ((alert.get("costs") or {}).get("rows") or {}).get(self.instrument)
        if row is None:
            return "high", (f"grade A plan touched its zone; {self.instrument} costs not priced "
                            "(they usually exceed the edge)")
        net = float(row["net_r"])
        if net > CRITICAL_MARGIN_R:
            return "critical", (f"grade A plan touched its zone with a stop wide enough to cover {self.instrument} "
                                f"costs (est. {net:+.2f}R after costs, unproven)")
        if net > 0:
            return "high", (f"grade A plan touched its zone; est. {net:+.2f}R after {self.instrument} costs is within "
                            f"the margin of error (critical needs more than {CRITICAL_MARGIN_R:+.2f}R)")
        return "high", (f"grade A plan touched its zone, but {self.instrument} costs exceed its edge here "
                        f"(est. {net:+.2f}R after costs)")

    def _rule(self, alert: dict[str, Any]) -> tuple[str, str]:
        kind = str(alert.get("kind", ""))
        symbol = str(alert.get("symbol", ""))
        index = is_index(symbol)
        if kind.startswith("zone_") and index:
            return "low", "zone trades lost money on indices in the backtest"
        if kind == "zone_touched":
            grade = str(alert.get("grade") or "")
            if alert.get("plan") and grade == "A":
                return self._grade_a(alert)
            if alert.get("plan") and grade in PLAN_WHY:
                return "low", PLAN_WHY[grade]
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
            heavy = heavyweight(symbol)
            if heavy is not None:
                return "medium", f"{what} on a heavyweight ({heavy[1] * 100:.0f}% of {heavy[0]})"
            return "low", what
        if kind == "CHoCH" and index:
            return "medium", "change of character on an index"
        return "low", "context only"


def parse_windows(value: Any) -> tuple[tuple[int, int, str], ...]:
    """``["12:00-13:00 critical", "15:15-15:30 off"]`` (or one string, one window per line or
    comma) -> ((720, 780, "critical"), ...). Times are IST; a window ends just before its end time."""
    if not value:
        return ()
    items = re.split(r"[\n,;]", value) if isinstance(value, str) else list(value)
    out: list[tuple[int, int, str]] = []
    for item in items:
        if isinstance(item, (list, tuple)) and len(item) == 3:
            start, end, level = int(item[0]), int(item[1]), str(item[2])
        else:
            text = str(item).strip().lower()
            if not text:
                continue
            m = _WINDOW.match(text)
            if not m:
                raise ValueError(f"time window '{item}' should look like 12:00-13:00 critical")
            h1, m1, h2, m2, level = int(m[1]), int(m[2]), int(m[3]), int(m[4]), m[5]
            start, end = h1 * 60 + m1, h2 * 60 + m2
        if level not in WINDOW_LEVELS:
            raise ValueError(f"window level must be one of {WINDOW_LEVELS}")
        if not 0 <= start < end <= 24 * 60:
            raise ValueError("a window must start before it ends, within one day")
        out.append((start, end, level))
    return tuple(out)


def window_text(windows: tuple[tuple[int, int, str], ...]) -> list[str]:
    return [f"{s // 60:02d}:{s % 60:02d}-{e // 60:02d}:{e % 60:02d} {lv}" for s, e, lv in windows]


@dataclass(frozen=True)
class NotifyPrefs:
    level: str = "high"
    core: frozenset[str] = frozenset()
    muted: frozenset[str] = frozenset()
    cooldown_min: int = 5
    max_per_hour: int = 10
    critical_per_hour: int = 4
    windows: tuple[tuple[int, int, str], ...] = ()
    digest_min: int = 0

    def __post_init__(self) -> None:
        if self.level not in LEVELS:
            raise ValueError(f"level must be one of {LEVELS}")
        if self.cooldown_min < 0 or self.max_per_hour < 1 or self.critical_per_hour < 1:
            raise ValueError("cooldown must be 0+ minutes and the hourly caps at least 1")
        if self.digest_min not in DIGEST_CHOICES:
            raise ValueError(f"digest interval must be one of {DIGEST_CHOICES} minutes")

    def level_at(self, ts: int) -> tuple[str, str | None]:
        """The level in force at ``ts`` and, when a time window set it, that window's label."""
        minute = ist_seconds_of_day(ts) // 60
        for start, end, level in self.windows:
            if start <= minute < end:
                return level, window_text(((start, end, level),))[0]
        return self.level, None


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
    _critical: deque[int] = field(default_factory=deque)    # critical send times in the last hour
    _last_by_symbol: dict[str, int] = field(default_factory=dict)
    _seen: dict[tuple[str, str, str], int] = field(default_factory=dict)
    _last_digest: int | None = None

    def effective_tier(self, alert: dict[str, Any]) -> str:
        tier = str(alert.get("tier", "low"))
        if alert.get("symbol") in self.prefs.core and RANK[tier] < RANK["high"]:
            return LEVELS[RANK[tier] + 1]  # core symbols are one step louder, never critical
        return tier

    def decide(self, alert: dict[str, Any]) -> Decision:
        now = int(alert.get("ts", 0))
        symbol = str(alert.get("symbol", ""))
        tier = self.effective_tier(alert)
        level, window = self.prefs.level_at(now)
        if RANK[tier] < RANK[level]:
            where = f" during {window}" if window else ""
            if level == "off":
                return Decision(False, f"quiet hours{where}")
            return Decision(False, f"{tier} is below your level ({level} and up{where})")
        if symbol in self.prefs.muted:
            return Decision(False, f"{symbol} is muted in Settings")
        if self.snoozed.get(symbol, 0) > now:
            return Decision(False, f"{symbol} is snoozed")
        # One zone, or one price level, is one event: the same opening-range level swept on the 5m and the
        # 15m chart must not buzz twice.
        key = (symbol, str(alert.get("kind", "")), str(alert.get("zone_id") or alert.get("level") or ""))
        if now - self._seen.get(key, -DEDUPE_SEC - 1) <= DEDUPE_SEC:
            return Decision(False, "duplicate of an alert sent minutes ago")
        for times in (self._sent, self._critical):
            while times and now - times[0] >= HOUR_SEC:
                times.popleft()
        if tier == "critical":
            if len(self._critical) >= self.prefs.critical_per_hour:
                self.held.append(alert)
                return Decision(False, f"critical cap of {self.prefs.critical_per_hour} an hour reached "
                                       "(it is in the digest)")
            self._critical.append(now)
        else:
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
        self.prefs = replace(self.prefs, level=level)

    def take_held(self) -> list[dict[str, Any]]:
        items = list(self.held)
        self.held.clear()
        return items

    def digest_due(self, now: int) -> list[dict[str, Any]] | None:
        """Held alerts when the pushed digest is due (every ``digest_min`` minutes), else None."""
        if self.prefs.digest_min <= 0:
            return None
        if self._last_digest is None:
            self._last_digest = now
            return None
        if now - self._last_digest < self.prefs.digest_min * 60:
            return None
        self._last_digest = now
        return self.take_held() or None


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
