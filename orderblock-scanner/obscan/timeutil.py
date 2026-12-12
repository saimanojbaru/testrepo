"""Time helpers. All engine timestamps are UTC epoch seconds; session logic runs in IST.

India has no daylight saving, so IST is a fixed +05:30 offset and plain arithmetic is exact.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

IST_OFFSET_SEC = 5 * 3600 + 30 * 60
IST = timezone(timedelta(seconds=IST_OFFSET_SEC), "IST")
SECONDS_PER_DAY = 86400


def ist_day(ts: int) -> int:
    """Day number (days since epoch) of the IST calendar date containing ``ts``."""
    return (ts + IST_OFFSET_SEC) // SECONDS_PER_DAY


def ist_seconds_of_day(ts: int) -> int:
    return (ts + IST_OFFSET_SEC) % SECONDS_PER_DAY


def day_start_utc(day: int) -> int:
    """UTC epoch of 00:00 IST on ``day``."""
    return day * SECONDS_PER_DAY - IST_OFFSET_SEC


def session_open_ts(ts: int, open_min: int) -> int:
    return day_start_utc(ist_day(ts)) + open_min * 60


def session_close_ts(ts: int, close_min: int) -> int:
    return day_start_utc(ist_day(ts)) + close_min * 60


def in_session(ts: int, open_min: int, close_min: int) -> bool:
    sec = ist_seconds_of_day(ts)
    return open_min * 60 <= sec < close_min * 60


def bucket_start(ts: int, tf_min: int, open_min: int) -> int:
    """Left edge of the ``tf_min`` bar containing ``ts``, anchored to the session open.

    Anchoring to 09:15 keeps 60-minute bars on 09:15, 10:15, ... like NSE charts do.
    """
    open_ts = session_open_ts(ts, open_min)
    step = tf_min * 60
    return open_ts + ((ts - open_ts) // step) * step


def to_epoch(dt: datetime) -> int:
    """Convert a datetime to epoch seconds; naive datetimes are treated as IST."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return int(dt.timestamp())


def parse_timestamp(text: str) -> int:
    """Parse epoch seconds/milliseconds or an ISO-8601 string (naive means IST)."""
    raw = text.strip()
    if not raw:
        raise ValueError("empty timestamp")
    if raw.lstrip("-").isdigit():
        value = int(raw)
        return value // 1000 if value > 10**11 else value
    try:
        return to_epoch(datetime.fromisoformat(raw))
    except ValueError as exc:
        raise ValueError(f"unrecognised timestamp {raw!r}") from exc


def fmt_ist(ts: int, with_date: bool = False) -> str:
    dt = datetime.fromtimestamp(ts, IST)
    return dt.strftime("%Y-%m-%d %H:%M" if with_date else "%H:%M")
