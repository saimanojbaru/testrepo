"""The NIFTY option-chain recorder, read-only: snapshots of the current and the next weekly expiry, the 13 strikes
nearest the money (50-point steps), every five seconds from 09:05 to 15:30 IST on trading days, to one CSV a day
beside the settings (chain/nifty-chain-YYYY-MM-DD.csv).

Each snapshot asks for all its contracts at once, with NIFTY itself and (0.26.0) Bank Nifty and India VIX, whose
levels are written beside NIFTY on every row, of the broker the app is logged in with: from the option stream while
it is live (0.24.0: 09:15-15:10, on a connection of its own, ``feeds/optionstream.py``) and in one full-quote request
otherwise, contract by contract; the ``source`` column says which (a day's file begun by an older version keeps its
columns). It is market data only and places no orders. The shadow bucket's fills come from
the same snapshots (the controller adds their legs to the request, and they are written too), so the file holds every
quote those fills were priced at. The phone keeps the newest ``KEEP_FILES`` days; the Signals tab shares a day's
file."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .calendar import is_session
from .indices import BY_SYMBOL, VIX
from .options import Contract, OptionDesk, Quote
from .timeutil import day_start_utc, ist_day, ist_seconds_of_day

log = logging.getLogger(__name__)

UNDERLYING = "NIFTY"
STRIKE_STEP = 50
SIDE_STRIKES = 6            # strikes each side of the one nearest the money: 13 in all
EXPIRIES = 2                # the current weekly and the next
EVERY_SEC = 5
FROM_MIN = 9 * 60 + 5       # 09:05, before the open: the book as the day starts
TO_MIN = 15 * 60 + 30       # 15:30, the close: the snapshot at 15:30:00 is the day's last
FRESH_SEC = 15              # a snapshot newer than this means it is recording
PAUSE_AFTER = 3             # failures in a row before it waits longer between tries (a list that will not load)
PAUSE_SEC = 30
KEEP_FILES = 10             # days kept on the phone, newest first: about 34 MB a day (estimated from a typical row)
FOLDER = "chain"
NAME = re.compile(r"^nifty-chain-(\d{4}-\d{2}-\d{2})\.csv$")
COLUMNS = ("time", "epoch", "spot", "expiry", "strike", "type", "ltp", "bid", "bid_qty", "ask", "ask_qty", "oi",
           "volume", "last_trade_epoch", "source", "banknifty", "vix", "bid_qty5", "ask_qty5")
SOURCE_COLUMNS = COLUMNS[:15]  # 0.24 to 0.25: no Bank Nifty, VIX or five-level book
OLD_COLUMNS = COLUMNS[:14]     # 0.21 to 0.23: no source column (every price was a request's)
CONTEXT = ("BANKNIFTY", VIX.symbol)  # index levels written beside NIFTY on every row, asked in the same request
HEADER = ",".join(COLUMNS) + "\n"
EPOCH_DAY = date(1970, 1, 1)
WHAT = (f"NIFTY options, current and next weekly, the {2 * SIDE_STRIKES + 1} strikes nearest the money "
        f"({STRIKE_STEP}-point steps), every {EVERY_SEC} s from 09:05 to 15:30: last price, bid and ask with their "
        "quantities, the quantity on the best five bids and offers, OI, volume and last trade time, plus NIFTY, "
        "Bank Nifty and India VIX, and where each price came from (stream or request). One CSV a day. Market data "
        "only: no orders.")


@dataclass
class Snapshot:
    at: int                          # when the quotes came, exchange time
    spot: float | None               # NIFTY then: the exchange's quote, else the feed's last price
    contracts: list[Contract]        # every option asked: the band and any shadow legs
    quotes: dict[str, Quote]         # by contract key; a contract the broker did not price is absent
    levels: dict[str, float] = field(default_factory=dict)  # Bank Nifty and India VIX then, by symbol, when priced


def index_contract(broker: str, symbol: str = UNDERLYING) -> Contract | None:
    """An index (NIFTY by default), asked in the same request as the options, so each snapshot's levels are the
    exchange's at that moment. None for the practice desk, which has no index quotes."""
    spec = VIX if symbol == VIX.symbol else BY_SYMBOL[symbol]
    key = {"upstox": spec.upstox, "kite": spec.kite}.get(broker, "")
    return Contract(key, symbol, "IDX", 0.0, 0, 0, spec.name) if key else None


def band(listed: Iterable[Contract], spot: float, now: int) -> list[Contract]:
    """The contracts to record: calls and puts at the 13 strikes centred on the one nearest ``spot``, for the two
    nearest expiries still trading (an expiry's contracts trade until its 15:30)."""
    live = [c for c in listed if c.expiry >= now and c.kind in ("CE", "PE")]
    expiries = set(sorted({c.expiry for c in live})[:EXPIRIES])
    atm = round(spot / STRIKE_STEP) * STRIKE_STEP
    strikes = {float(atm + STRIKE_STEP * i) for i in range(-SIDE_STRIKES, SIDE_STRIKES + 1)}
    return sorted((c for c in live if c.expiry in expiries and c.strike in strikes),
                  key=lambda c: (c.expiry, c.strike, c.kind))


def take(desk: OptionDesk, spot: float | None, extra: Sequence[Contract], record: bool, watched: set[str],
         clock: Callable[[], float]) -> Snapshot:
    """One request to the broker for ``extra`` (the shadow bucket's legs) and, when ``record``, the band around
    ``spot`` and NIFTY. It waits on the network, so the app runs it off the event loop."""
    contracts = {c.key: c for c in extra}
    index = index_contract(desk.broker) if record else None
    if record and not spot and index is not None:  # the feed has no NIFTY price yet: the broker's, first
        first = desk.quotes([index], 0.0, live=True).get(index.key)
        spot = first.ltp if first is not None and first.ltp > 0 else None
    if record and spot:
        for c in band(desk.contracts(UNDERLYING, spot, watched), spot, int(clock())):
            contracts.setdefault(c.key, c)
    context = [c for c in (index_contract(desk.broker, s) for s in CONTEXT) if c is not None] if record else []
    asked = [*contracts.values(), *([index] if index is not None else []), *context]
    quotes = desk.quotes(asked, spot or 0.0, live=True) if asked else {}
    level = quotes.pop(index.key, None) if index is not None else None
    levels = {}
    for c in context:
        got = quotes.pop(c.key, None)
        if got is not None and got.ltp > 0:
            levels[c.underlying] = got.ltp
    return Snapshot(int(clock()), level.ltp if level is not None and level.ltp > 0 else spot,
                    list(contracts.values()), quotes, levels)


def lines(snap: Snapshot, columns: Sequence[str] = COLUMNS) -> list[str]:
    """A snapshot as CSV rows, one per contract the broker priced, in the order of ``columns``: ``COLUMNS`` for a
    new day's file, or the shorter layout a day's file begun by an older version has (it keeps it to the end of the
    day). The five-level quantities are blank when the broker sent no book."""
    when, spot = hms(snap.at), _num(snap.spot)
    bank, vix = _num(snap.levels.get("BANKNIFTY")), _num(snap.levels.get(VIX.symbol))
    out = []
    for c in snap.contracts:
        q = snap.quotes.get(c.key)
        if q is None:
            continue
        row = (when, str(snap.at), spot, day_text(ist_day(c.expiry)), _num(c.strike), c.kind, _num(q.ltp),
               _num(q.bid), _num(q.bid_qty), _num(q.ask), _num(q.ask_qty), _num(q.oi), _num(q.volume),
               str(q.ltt) if q.ltt else "", q.src, bank, vix, _num(q.bid_qty5 or None), _num(q.ask_qty5 or None))
        out.append(",".join(row[:len(columns)]) + "\n")
    return out


class ChainRecorder:
    """When a snapshot is due, writing it to the day's file, and how the recording is going."""

    def __init__(self, folder: Path | None) -> None:
        self.folder = folder            # chain/ beside the settings; None records nothing (tests)
        self._slot = -1                 # the last five-second slot a snapshot was taken in
        self.last_at: int | None = None
        self.last_rows = 0
        self.snapshots = 0              # today, since the app started
        self._day = -1
        self.error: tuple[int, str] | None = None
        self.fails = 0                  # failed snapshots in a row
        self._layout: tuple[Path, tuple[str, ...]] | None = None  # a day's file and the columns it began with

    @staticmethod
    def in_window(now: int) -> bool:
        sec = ist_seconds_of_day(now)
        return is_session(ist_day(now)) and FROM_MIN * 60 <= sec <= TO_MIN * 60

    def claim(self, now: int, with_quotes: bool = False) -> bool:
        """Whether to take a snapshot now: once in each five-second slot of the window, and whenever the shadow bucket
        asks for quotes in it, so the file holds the quotes its fills used. The slot is taken here, so a request that
        fails is not repeated within it."""
        if self.folder is None or not self.in_window(now):
            return False
        if (not with_quotes and self.fails >= PAUSE_AFTER and self.error is not None
                and now - self.error[0] < PAUSE_SEC):
            return False  # failing again and again: every 30 s, not every 5, until one works
        slot = now // EVERY_SEC
        if slot <= self._slot and not with_quotes:
            return False
        self._slot = max(self._slot, slot)
        return True

    def write(self, snap: Snapshot) -> int:
        """Appends a snapshot's rows to its day's file. A new file starts with the header, and the oldest beyond
        ``KEEP_FILES`` go. Returns the rows written."""
        if self.folder is None:
            return 0
        day = ist_day(snap.at)
        path = self.folder / file_name(day)
        new = not path.is_file() or path.stat().st_size == 0
        rows = lines(snap, COLUMNS if new else self._columns(path))
        if not rows:
            self.error = (snap.at, "no NIFTY price to pick the strikes from" if snap.spot is None
                          else "the broker sent no quotes for the NIFTY options")
            return 0
        self.folder.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="") as fh:
            fh.write((HEADER if new else "") + "".join(rows))
        if new:
            self._layout = (path, COLUMNS)
            self._prune()
        if day != self._day:
            self._day, self.snapshots = day, 0
        self.snapshots += 1
        self.last_at, self.last_rows, self.error, self.fails = snap.at, len(rows), None, 0
        return len(rows)

    def _columns(self, path: Path) -> tuple[str, ...]:
        """The columns a day's file began with, read from its header once, so a file begun by an older version keeps
        its layout to the end of the day (14 columns from 0.21-0.23, 15 from 0.24-0.25)."""
        if self._layout is None or self._layout[0] != path:
            try:
                with path.open(encoding="utf-8") as fh:
                    head = tuple(fh.readline().strip().split(","))
            except OSError:
                head = COLUMNS
            self._layout = (path, next((c for c in (OLD_COLUMNS, SOURCE_COLUMNS) if head == c), COLUMNS))
        return self._layout[1]

    def failed(self, now: int, exc: BaseException) -> None:
        self.error = (now, (str(exc) or type(exc).__name__)[:160])
        self.fails += 1

    def _prune(self) -> None:
        assert self.folder is not None
        for old in sorted(p for p in self.folder.iterdir() if NAME.match(p.name))[:-KEEP_FILES]:
            try:
                old.unlink()
            except OSError:
                log.warning("could not delete the old option-chain file %s", old.name)

    def files(self) -> list[dict[str, Any]]:
        """The days on the phone, newest first: name, day and size in bytes."""
        if self.folder is None or not self.folder.is_dir():
            return []
        out = []
        for path in sorted((p for p in self.folder.iterdir() if NAME.match(p.name)), reverse=True):
            try:
                size = path.stat().st_size
            except OSError:
                continue
            out.append({"name": path.name, "day": path.name[12:22], "size": size})
        return out

    def path(self, name: str) -> Path | None:
        """A day's file, only by its exact name: nothing else in the folder, nor outside it."""
        if self.folder is None or not NAME.match(name):
            return None
        path = self.folder / name
        return path if path.is_file() else None

    def view(self, now: int, blocked: str | None) -> dict[str, Any]:
        """The Signals tab's recorder card. ``blocked``: why the app cannot record now (no login, a practice feed)."""
        files = self.files()
        status, line = self._status(now, blocked)
        return {"status": status, "line": line, "what": WHAT, "every_sec": EVERY_SEC, "keep": KEEP_FILES,
                "columns": list(COLUMNS), "last": hms(self.last_at) if self.last_at is not None else None,
                "rows": self.last_rows, "snapshots": self.snapshots,
                "today": next((f for f in files if f["name"] == file_name(ist_day(now))), None), "files": files,
                "error": self.error[1] if self.error else None}

    def _status(self, now: int, blocked: str | None) -> tuple[str, str]:
        if self.folder is None:
            return "off", "Not recording: the app has no folder for the files here."
        if blocked:
            return "off", blocked
        if not self.in_window(now):
            return "waiting", f"Next snapshot at {next_start(now)}."
        if self.error is not None and (self.last_at is None or self.error[0] >= self.last_at):
            again = (f"It tries again every {EVERY_SEC} s." if self.fails < PAUSE_AFTER else
                     f"{self.fails} failed in a row: it tries every {PAUSE_SEC} s until one works.")
            return "error", f"The snapshot at {hms(self.error[0])} failed ({self.error[1]}). {again}"
        if self.last_at is not None and now - self.last_at <= FRESH_SEC:
            return "recording", (f"Recording every {EVERY_SEC} s: last snapshot {hms(self.last_at)}, "
                                 f"{self.last_rows} rows.")
        return "starting", "Starting: the first snapshot comes within a few seconds."


def next_start(now: int) -> str:
    """When the next window opens, in words: "09:05 today", "09:05 on Tue 29 Dec"."""
    today = ist_day(now)
    for day in range(today, today + 15):
        if is_session(day) and now < day_start_utc(day) + TO_MIN * 60:
            return "09:05 today" if day == today else f"09:05 on {(EPOCH_DAY + timedelta(days=day)):%a %d %b}"
    return "09:05 on the next trading day"


def file_name(day: int) -> str:
    return f"nifty-chain-{day_text(day)}.csv"


def day_text(day: int) -> str:
    return (EPOCH_DAY + timedelta(days=day)).isoformat()


def hms(ts: int) -> str:
    sec = ist_seconds_of_day(ts)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _num(value: float | None) -> str:
    """A number as short as it reads: 26000, 312.45, 0.05; empty when missing."""
    if value is None:
        return ""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")
