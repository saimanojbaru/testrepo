"""What is scheduled today: option expiries (computed) and the events you enter yourself.

Expiries follow the exchanges' rules: NSE expires on Tuesdays (NIFTY weekly; BANKNIFTY, FINNIFTY,
MIDCPNIFTY and stock options monthly, on the last Tuesday), BSE on Thursdays (SENSEX weekly,
BANKEX monthly). Holiday shifts are not known to the app: in a holiday week, check the exchange
circular (the broker's contract list, which the option overlay reads, always has the real date).

Events come from Settings, one per line: ``YYYY-MM-DD [HH:MM] label``, for example
``2026-12-05 10:00 RBI policy`` or ``2026-12-18 TCS results``. An event that names a watched
symbol concerns that symbol; one that names none (a policy decision, a budget) concerns them all.
On the day, the cards and plan alerts it concerns say so. The backtest never conditioned on
events, so this is a warning, not a filter. One kind changes the data: a split, bonus or demerger
on its ex-date (``2026-12-15 ITC bonus 1:10``) cuts that stock's warm-up history there
(``quality.trim_jumps``), however small the price change.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .config import NSE_CLOSE_MIN
from .options import THURSDAY, TUESDAY, _expiry_day
from .timeutil import day_start_utc, ist_day

_EVENT = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})(?:\s+(\d{1,2}):(\d{2}))?\s+(.+?)\s*$")
_ACTION = re.compile(r"\b(split|bonus|demerger|consolidation|corporate action)\b", re.IGNORECASE)
MAX_EVENTS = 200
# (underlying, weekday, weekly): the schedule each contract family follows.
SCHEDULE = (("NIFTY", TUESDAY, True), ("BANKNIFTY", TUESDAY, False), ("FINNIFTY", TUESDAY, False),
            ("MIDCPNIFTY", TUESDAY, False), ("stock options", TUESDAY, False),
            ("SENSEX", THURSDAY, True), ("BANKEX", THURSDAY, False))
# Exchange holidays on fixed dates (Republic Day, Ambedkar Jayanti, Maharashtra Day, Independence Day, Gandhi
# Jayanti, Christmas). Festival holidays move every year and are not known here.
FIXED_HOLIDAYS = frozenset({(1, 26), (4, 14), (5, 1), (8, 15), (10, 2), (12, 25)})


@dataclass(frozen=True, slots=True)
class CalendarEvent:
    day: int            # IST day number
    minute: int | None  # IST minute of the day, if a time was given
    label: str

    def as_dict(self) -> dict[str, Any]:
        when = None if self.minute is None else f"{self.minute // 60:02d}:{self.minute % 60:02d}"
        return {"date": _date_text(self.day), "time": when, "label": self.label}


def _date_text(day: int) -> str:
    return datetime.fromtimestamp(day * 86400, UTC).strftime("%Y-%m-%d")


def parse_events(lines: Any) -> tuple[CalendarEvent, ...]:
    """Settings text (a string with one event per line, or a list of lines) -> events, in date order."""
    if not lines:
        return ()
    items = lines.splitlines() if isinstance(lines, str) else list(lines)
    out = []
    for item in items:
        text = str(item).strip()
        if not text:
            continue
        m = _EVENT.match(text)
        if not m:
            raise ValueError(f"event '{text}' should look like 2026-12-05 10:00 RBI policy")
        try:
            d = date.fromisoformat(m[1])
        except ValueError as exc:
            raise ValueError(f"event '{text}' has an invalid date") from exc
        minute = None
        if m[2] is not None:
            hh, mm = int(m[2]), int(m[3])
            if hh > 23 or mm > 59:
                raise ValueError(f"event '{text}' has an invalid time")
            minute = hh * 60 + mm
        out.append(CalendarEvent((d - date(1970, 1, 1)).days, minute, m[4][:80]))
    if len(out) > MAX_EVENTS:
        raise ValueError(f"at most {MAX_EVENTS} events")
    return tuple(sorted(out, key=lambda e: (e.day, e.minute or 0)))


def event_text(events: tuple[CalendarEvent, ...]) -> list[str]:
    return [" ".join(filter(None, [e.as_dict()["date"], e.as_dict()["time"], e.label])) for e in events]


def is_session(day: int) -> bool:
    """A weekday that is not a fixed-date exchange holiday (``day`` counts days from 1 Jan 1970)."""
    when = date(1970, 1, 1) + timedelta(days=day)
    return when.weekday() < 5 and (when.month, when.day) not in FIXED_HOLIDAYS


def session_before(day: int) -> int:
    """The last session day before ``day``."""
    before = day - 1
    while not is_session(before):
        before -= 1
    return before


def prev_session_close(day: int) -> int:
    """15:30 on the last session before ``day``."""
    return day_start_utc(session_before(day)) + NSE_CLOSE_MIN * 60


def nifty_expiry(day: int) -> int:
    """NIFTY's weekly options expiry on or after IST ``day``: the Tuesday, or the session before it when that Tuesday
    is a fixed-date holiday (a festival holiday is not known here)."""
    tuesday = _expiry_day(day, TUESDAY, weekly=True)
    expiry = tuesday if is_session(tuesday) else session_before(tuesday)
    return expiry if expiry >= day else nifty_expiry(tuesday + 1)


def expiries_on(day: int) -> list[str]:
    """The contract families whose options expire on IST ``day`` (holiday shifts aside)."""
    return [name for name, weekday, weekly in SCHEDULE if _expiry_day(day, weekday, weekly) == day]


def today(ts: float, events: tuple[CalendarEvent, ...] = (), ahead_days: int = 7) -> dict[str, Any]:
    """Today's expiries and events, and the events of the next ``ahead_days`` days."""
    day = ist_day(int(ts))
    return {"date": _date_text(day), "expiries": expiries_on(day),
            "events": [e.as_dict() for e in events if e.day == day],
            "upcoming": [e.as_dict() for e in events if day < e.day <= day + ahead_days]}


def calendar_text(info: dict[str, Any]) -> str:
    lines = [f"Today {info['date']}"]
    lines.append("Expiring today: " + (", ".join(info["expiries"]) if info["expiries"] else "nothing")
                 + " (holiday shifts aside)")
    for e in info["events"]:
        lines.append(f"Event: {e['time'] + ' ' if e['time'] else ''}{e['label']}")
    if info["upcoming"]:
        lines.append("Coming up: " + "; ".join(f"{e['date']} {e['label']}" for e in info["upcoming"]))
    elif not info["events"]:
        lines.append("No events entered for the week ahead (add them in Settings).")
    return "\n".join(lines)


def _names(label: str, symbol: str) -> bool:
    """True when ``label`` names ``symbol`` as a whole word ("TCS results" names TCS, not TCSL)."""
    pattern = rf"(?<![A-Z0-9&-]){re.escape(symbol.upper())}(?![A-Z0-9&-])"
    return re.search(pattern, label.upper()) is not None


def corporate_actions(events: tuple[CalendarEvent, ...], symbols: Iterable[str],
                      today: int | None = None) -> dict[str, int]:
    """Symbol -> ex-date (IST day) of the latest split, bonus or demerger entered for it (on or
    before ``today`` when given): the warm-up cuts its history there."""
    watched = list(symbols)
    out: dict[str, int] = {}
    for e in events:
        if not _ACTION.search(e.label) or (today is not None and e.day > today):
            continue
        for symbol in watched:
            if _names(e.label, symbol):
                out[symbol] = max(out.get(symbol, e.day), e.day)
    return out


def for_symbol(events: list[dict[str, Any]], symbol: str, symbols: Iterable[str]) -> list[str]:
    """The events (as ``today`` lists them) that concern ``symbol``: those naming it, and those
    naming no watched symbol at all (market-wide)."""
    watched = list(symbols)
    out = []
    for e in events:
        named = [s for s in watched if _names(e["label"], s)]
        if not named or symbol in named:
            out.append(f"{e['time']} {e['label']}" if e["time"] else e["label"])
    return out


def expiring(symbol: str, expiries: list[str], index: bool) -> bool:
    """Whether ``symbol``'s options expire today: an index by its own schedule, a stock monthly."""
    return symbol in expiries if index else "stock options" in expiries
