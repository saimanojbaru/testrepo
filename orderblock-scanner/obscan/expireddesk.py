"""The expired-history job (read-only), run on the engine's loop beside the scanner and never inside it.

It makes only the three GETs of :mod:`obscan.expired`, on an HTTP client of its own with the app's Upstox login. It
opens no connection to the live feed, places nothing, reads no portfolio or funds, and changes no setting. Before
every request it checks three things:

* that it is outside 09:00-15:31 on a trading day. Inside that window it waits and carries on at 15:31 by itself;
* that the Upstox login is fresh. The login ends at 03:30 every night: the job waits for the next one, then goes on;
* that the pace stays inside Upstox's limits (50 a second, 500 a minute, 2,000 in 30 minutes). Here that means one
  request a second at most, and 1,500 in any 30 minutes.

A 429 or a 5xx answer backs off (30 s, doubling to 10 minutes) and tries again. After eight in a row the job pauses
and says why. Its place is kept on disk: ``state.json``, each finished contract's rows in ``work/<expiry>/``, and
packed zips in ``out/`` until they are saved to Download/upstox_expired (on a computer they stay in ``out/``). A stop,
a crash or an app update so loses at most the contract being fetched. "Test (1 contract)" takes one contract of Set
A's first expiry through every step, and the full job starts only after a test has passed.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import logging
import os
import shutil
import time
import urllib.error
from collections import deque
from collections.abc import Awaitable, Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

from .calendar import is_session
from .expired import (
    API,
    FOLDER,
    MAX_ZIP_BYTES,
    SET_ORDER,
    SETS,
    Contract,
    Target,
    candles_url,
    contract_rows,
    contracts_url,
    expiries_url,
    pack,
    parse_candles,
    parse_contracts,
    parse_expiries,
    targets_for,
)
from .net import BrokerError, Http, UrllibHttp
from .settings import BrokerAuth, SettingsStore, token_fresh
from .timeutil import day_start_utc, ist_day, ist_seconds_of_day

log = logging.getLogger(__name__)

BLOCK_FROM_SEC = 9 * 3600                # 09:00 IST
BLOCK_UNTIL_SEC = 15 * 3600 + 31 * 60    # 15:31 IST
MIN_GAP_SEC = 1.0                        # at most one request a second
SPAN_SEC = 1800
MAX_IN_SPAN = 1500                       # Upstox allows 2,000 in 30 minutes
BACKOFF_SEC = (30, 60, 120, 240, 480, 600, 600, 600)
LOGIN_POLL_SEC = 60
TOKEN_RELOAD_SEC = 60
NAP_MAX_SEC = 300
TEST_TRIES = 3                           # contracts tried before a test says Upstox served no candle
MAX_REFUSED_IN_ROW = 25                  # refused requests in a row that pause the job instead of skipping on
ERRORS_KEPT = 20
FILES_SHOWN = 30
DONE = ("saved", "empty")
Saver = Callable[[str, str], str]
Sleeper = Callable[[float], Awaitable[None]]


class Halted(Exception):
    """Stop was pressed."""


class Paused(Exception):
    """The job cannot go on by itself; the message says why."""


class Skipped(Exception):
    """Upstox refused this one request (a 4xx other than 401 or 403): noted, and the job goes on."""


def blocked_until(now: float) -> int | None:
    """15:31 today when ``now`` falls in 09:00-15:31 on a trading day; None when the job may run."""
    ts = int(now)
    day = ist_day(ts)
    if is_session(day) and BLOCK_FROM_SEC <= ist_seconds_of_day(ts) < BLOCK_UNTIL_SEC:
        return day_start_utc(day) + BLOCK_UNTIL_SEC
    return None


class Pacer:
    """At most one request every ``gap`` seconds, and ``cap`` requests in any ``span`` seconds."""

    def __init__(self, gap: float = MIN_GAP_SEC, cap: int = MAX_IN_SPAN, span: float = SPAN_SEC) -> None:
        self.gap, self.cap, self.span = gap, cap, span
        self.sent: deque[float] = deque()

    def wait(self, now: float) -> float:
        while self.sent and now - self.sent[0] >= self.span:
            self.sent.popleft()
        wait = self.sent[-1] + self.gap - now if self.sent else 0.0
        if len(self.sent) >= self.cap:
            wait = max(wait, self.sent[0] + self.span - now)
        return max(0.0, wait)

    def note(self, now: float) -> None:
        self.sent.append(now)

    def recent(self, now: float) -> dict[str, int]:
        """The last ``span``'s requests counted by minute, to carry the limit across an app restart."""
        counts: dict[str, int] = {}
        for t in self.sent:
            if now - t < self.span:
                key = str(int(t // 60))
                counts[key] = counts.get(key, 0) + 1
        return counts

    def restore(self, counts: dict[str, int]) -> None:
        """Each minute's requests counted as sent at the minute's end: never earlier than they were."""
        for minute, n in sorted((int(k), int(v)) for k, v in counts.items()):
            self.sent.extend([(minute + 1) * 60.0] * n)


def failure(exc: BrokerError) -> str:
    """"login" (401), "plan" (403: Upstox Plus), "retry" (429, a 5xx or no answer) or "skip" (any other 4xx)."""
    cause = exc.__cause__
    status = cause.code if isinstance(cause, urllib.error.HTTPError) else None
    if status == 401:
        return "login"
    if status == 403:
        return "plan"
    if status is None or status == 429 or status >= 500:
        return "retry"
    return "skip"


def fresh_state() -> dict[str, Any]:
    return {"v": 1, "sets": ["A"], "status": "idle", "reason": "", "listed": [], "expiries": {}, "plan": [],
            "targets": {}, "requests": 0, "bytes": 0, "skipped": 0, "errors": [], "files": [], "test": None,
            "recent": {}}


def _write_gz(path: Path, body: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(gzip.compress(body, 6))
    os.replace(tmp, path)


def _bodies(work: Path, count: int) -> Iterator[bytes]:
    for i in range(count):
        path = work / f"c{i:04d}.csv.gz"
        if path.exists():
            yield gzip.decompress(path.read_bytes())


def _span(body: bytes) -> tuple[str, str]:
    lines = body.decode().splitlines()
    return (lines[0].split(",")[1], lines[-1].split(",")[1]) if lines else ("", "")


class ExpiredDesk:
    def __init__(self, root: Path | None, store: SettingsStore | None, http: Http | None = None,
                 clock: Callable[[], float] = time.time, saver: Saver | None = None,
                 sleep: Sleeper | None = None) -> None:
        self.root = root
        self.store = store
        self.http = http or UrllibHttp(retry_waits=())  # backs off here, never in quick retries
        self.clock = clock
        self.saver = saver  # the phone's copy to Download/upstox_expired; None on a computer
        self._sleep = sleep
        self.pacer = Pacer()
        self.state = self._load()
        self.pacer.restore(self.state["recent"])
        self.mode = ""  # "job" or "test" while one runs
        self.step = ""  # what the job does before it fetches candles
        self.live = {"status": "", "reason": ""}
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._halt = False
        self._refused = 0
        self._auth: tuple[float, BrokerAuth | None] = (float("-inf"), None)
        self._bad_token = ""

    # ----- state -----------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        state = fresh_state()
        path = self.root / "state.json" if self.root is not None else None
        if path is None or not path.exists():
            return state
        try:
            saved = json.loads(path.read_text())
        except (OSError, ValueError):
            log.warning("expired history: state unreadable; starting afresh")
            return state
        state.update({k: v for k, v in saved.items() if k in state})
        if state["status"] == "running":  # the app stopped while it ran
            state["status"], state["reason"] = "stopped", "The app stopped while it ran: Resume carries on there."
        if isinstance(state["test"], dict) and state["test"].get("status") == "running":
            state["test"] = {**state["test"], "status": "failed", "detail": "the app stopped during the test"}
        return state

    def _save(self) -> None:
        if self.root is None:
            return
        self.state["recent"] = self.pacer.recent(self.clock())
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / "state.json.tmp"
        tmp.write_text(json.dumps(self.state))
        os.replace(tmp, self.root / "state.json")

    def _base(self) -> Path:
        if self.root is None:
            raise ValueError("needs the app's settings, where the Upstox login is kept")
        return self.root

    def _work(self, target: Target) -> Path:
        return self._base() / "work" / target.name

    def _out(self) -> Path:
        return self._base() / "out"

    def _info(self, target: Target) -> dict[str, Any]:
        return self.state["targets"].setdefault(target.name, {"contracts": None, "done": 0, "rows": 0, "state": ""})

    def _plan(self) -> list[Target]:
        chosen = set(self.state["sets"])
        return [Target.from_dict(t) for t in self.state["plan"] if t["set"] in chosen]

    def _set_live(self, status: str, reason: str) -> None:
        self.live = {"status": status, "reason": reason}

    def _error(self, what: str, detail: str) -> None:
        self.state["skipped"] += 1
        self.state["errors"] = [*self.state["errors"], {"at": int(self.clock()), "what": what,
                                                        "detail": detail[:300]}][-ERRORS_KEPT:]
        self._refused += 1
        if self._refused >= MAX_REFUSED_IN_ROW:
            raise Paused(f"Upstox refused {self._refused} requests in a row (the last: {detail[:200]}). Paused so "
                         "the night is not spent on refusals; Resume tries again.")

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    # ----- the API -----------------------------------------------------------------------------
    async def handle(self, method: str, route: str, body: dict[str, Any]) -> dict[str, Any]:
        if method == "GET" and route == "/api/expired":
            return self.view()
        if method != "POST":
            raise ValueError(f"{method} is not allowed on {route}")
        actions: dict[str, Callable[[], None]] = {
            "/api/expired/test": self.start_test, "/api/expired/start": lambda: self.start(body.get("sets")),
            "/api/expired/stop": self.stop, "/api/expired/clear": self.clear}
        if route not in actions:
            raise ValueError(f"no route {route}")
        actions[route]()
        return self.view()

    def start_test(self) -> None:
        self._may_start()
        self.state["test"] = {"status": "running", "at": int(self.clock())}
        self._launch("test", self._run_test())

    def start(self, sets: Any) -> None:
        chosen = [s for s in SET_ORDER if s in (sets if isinstance(sets, list) else ["A"])]
        if not chosen:
            raise ValueError(f"choose at least one of {list(SET_ORDER)}")
        self._may_start()
        if (self.state["test"] or {}).get("status") != "passed":
            raise ValueError("run Test (1 contract) first: it checks the login, Upstox Plus and the saving")
        self.state["sets"] = chosen
        self._launch("job", self._run_job())

    def stop(self) -> None:
        """Ends after the request in flight; the place is kept for Resume."""
        if not self.running:
            return
        self._halt = True
        if self._wake is not None:
            self._wake.set()

    def clear(self) -> None:
        """Forgets the job (its contract lists and unsaved rows too); saved files and the test result stay."""
        if self.running:
            raise ValueError("Stop first")
        if self.root is not None:
            shutil.rmtree(self.root / "work", ignore_errors=True)
            for tmp in self._out().glob("*.tmp"):
                tmp.unlink(missing_ok=True)
        self.state = {**fresh_state(), "test": self.state["test"], "files": self.state["files"]}
        self._save()

    def _may_start(self) -> None:
        if self.running:
            raise ValueError("already running: Stop it first")
        if self.store is None or self.root is None:
            raise ValueError("needs the app's settings, where the Upstox login is kept")
        if not self._token(self.clock()):
            raise ValueError("log in to Upstox first (Settings, Data feed); the login ends every night at 03:30")

    def _launch(self, mode: str, work: Awaitable[None]) -> None:
        self._halt = False
        self._refused = 0
        self.step = ""
        self._wake = asyncio.Event()
        self.mode = mode
        if mode == "job":
            self.state["status"], self.state["reason"] = "running", ""
        self._set_live("running", "")
        self._save()
        self._task = asyncio.create_task(self._guard(mode, work))

    async def _guard(self, mode: str, work: Awaitable[None]) -> None:
        outcome = ("done", "Every chosen expiry is saved.")
        try:
            await work
        except Halted:
            outcome = ("stopped", "Stopped. Resume carries on from the contract it was on.")
        except Paused as exc:
            outcome = ("paused", str(exc))
        except asyncio.CancelledError:
            outcome = ("stopped", "The app stopped: Resume carries on where it was.")
            raise
        except Exception as exc:  # the job must never take the engine down
            log.exception("expired history failed")
            outcome = ("paused", f"Unexpected error ({type(exc).__name__}: {exc}). Resume tries again.")
        finally:
            if mode == "job":
                self.state["status"], self.state["reason"] = outcome
            elif outcome[0] != "done":
                self.state["test"] = {**(self.state["test"] or {}), "status": "failed", "detail": outcome[1]}
            self.mode = self.step = ""
            self._set_live("", "")
            self._save()

    # ----- gating and requests ------------------------------------------------------------------
    def _token(self, now: float) -> str:
        read_at, auth = self._auth
        if now - read_at >= TOKEN_RELOAD_SEC or auth is None or not auth.access_token:
            auth = self.store.load().auth("upstox") if self.store is not None else None
            self._auth = (now, auth)
        if auth is None or not token_fresh(auth, "upstox", now) or auth.access_token == self._bad_token:
            return ""
        return auth.access_token

    async def _nap(self, seconds: float) -> None:
        if self._sleep is not None:
            await self._sleep(seconds)
            return
        with contextlib.suppress(TimeoutError):  # Stop wakes it at once
            await asyncio.wait_for(self._wake.wait(), timeout=seconds)

    async def _gate(self) -> str:
        while True:
            if self._halt:
                raise Halted
            now = self.clock()
            until = blocked_until(now)
            if until is not None:
                self._set_live("waiting", "Market hours: it runs only outside 09:00-15:31 on trading days, and "
                                          "carries on at 15:31 by itself.")
                await self._nap(min(until - now, NAP_MAX_SEC))
                continue
            token = self._token(now)
            if not token:
                self._set_live("waiting", "Waiting for a fresh Upstox login (it ends every night at 03:30). Log in "
                                          "under Settings, Data feed: it carries on by itself.")
                self._auth = (float("-inf"), None)
                await self._nap(LOGIN_POLL_SEC)
                continue
            wait = self.pacer.wait(now)
            if wait > 0:
                await self._nap(wait)
                continue
            self._set_live("running", "")
            return token

    async def _get(self, url: str) -> Any:
        if not url.startswith(API + "/"):
            raise ValueError("refused: only Upstox's expired-instruments API is called")
        tries = 0
        while True:
            token = await self._gate()
            self.pacer.note(self.clock())
            try:
                raw = await asyncio.to_thread(self.http.get, url, {"Accept": "application/json",
                                                                   "Authorization": f"Bearer {token}"})
            except BrokerError as exc:
                kind = failure(exc)
                if kind == "login":
                    self._bad_token = token
                    continue
                if kind == "plan":
                    raise Paused(f"Upstox refused this login the expired-instruments API ({exc}). Upstox serves "
                                 "it on its Plus plan only.") from exc
                if kind == "skip":
                    raise Skipped(str(exc)) from exc
                if tries >= len(BACKOFF_SEC):
                    raise Paused(f"Upstox kept failing ({exc}). Paused after {tries} tries; Resume tries again.") \
                        from exc
                wait = BACKOFF_SEC[tries]
                tries += 1
                self._set_live("waiting", f"Upstox did not answer properly; trying again in {wait} s "
                                          f"(try {tries} of {len(BACKOFF_SEC)}).")
                await self._nap(wait)
                continue
            self.state["requests"] += 1
            self.state["bytes"] += len(raw)
            self._refused = 0
            try:
                return json.loads(raw)
            except ValueError as exc:
                raise Skipped("Upstox's answer was not JSON") from exc

    # ----- the steps ------------------------------------------------------------------------------
    async def _expiries(self, und: str) -> list[date]:
        cached = self.state["expiries"].get(und)
        if cached is None:
            cached = [d.isoformat() for d in parse_expiries(await self._get(expiries_url(und)))]
            self.state["expiries"][und] = cached
            self._save()
        return [date.fromisoformat(d) for d in cached]

    async def _contracts(self, target: Target) -> list[Contract]:
        path = self._work(target) / "contracts.json"
        if path.exists():
            return [Contract.from_dict(c) for c in json.loads(path.read_text())]
        contracts = parse_contracts(await self._get(contracts_url(target.kind, target.und, target.expiry)),
                                    target.kind)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name("contracts.json.tmp")
        tmp.write_text(json.dumps([c.as_dict() for c in contracts]))
        os.replace(tmp, path)
        info = self._info(target)
        info["contracts"] = len(contracts)
        if not contracts:
            info["state"] = "empty"
        self._save()
        return contracts

    async def _candles(self, target: Target, contract: Contract, strict: bool = False) -> tuple[bytes, int]:
        candles: list[list[Any]] = []
        for start, end in target.chunks():
            try:
                candles += parse_candles(await self._get(candles_url(contract.key, start, end)))
            except Skipped as exc:
                if strict:
                    raise Paused(f"Upstox refused {contract.symbol or contract.key} for {start:%d %b}-{end:%d %b %Y}"
                                 f": {exc}") from exc
                self._error(f"{contract.symbol or contract.key}, {start:%d %b}-{end:%d %b %Y}", str(exc))
        return contract_rows(target, contract, candles)

    async def _deliver(self, path: Path, keep: bool = True) -> dict[str, Any]:
        entry = {"name": path.name, "bytes": path.stat().st_size, "uri": "", "where": str(path),
                 "at": int(self.clock())}
        if self.saver is not None:
            try:
                reply = json.loads(await asyncio.to_thread(self.saver, str(path), path.name))
            except Exception as exc:
                raise Paused(f"Could not save {path.name} to Download/{FOLDER}: {exc}") from exc
            if not reply.get("ok"):
                raise Paused(f"Could not save {path.name} to Download/{FOLDER}: {reply.get('error') or 'no reason'}")
            where = reply.get("where") or f"Download/{FOLDER}/{path.name}"  # older Android: the app's own folder
            entry.update(uri=str(reply.get("uri", "")), where=str(where))
            path.unlink(missing_ok=True)  # the copy in Download is the one kept
        if keep:
            self.state["files"] = [f for f in self.state["files"] if f["name"] != path.name] + [entry]
        return entry

    async def _run_test(self) -> None:
        fs = SETS["A"]
        targets = targets_for(fs, fs.unds[0], await self._expiries(fs.unds[0]))
        if not targets:
            raise Paused("Upstox listed no NIFTY expiry from 1 Jul to 30 Sep 2026.")
        target = targets[-1]  # the longest window, so whole calendar months are asked for, as the job will
        contracts = await self._contracts(target)
        calls = [c for c in contracts if c.option_type == "CE"] or contracts
        if not calls:
            raise Paused(f"Upstox listed no contract for {target.label()}.")
        mid = len(calls) // 2
        picks = list(dict.fromkeys(calls[min(max(mid + d, 0), len(calls) - 1)] for d in (0, -2, 2)))[:TEST_TRIES]
        for contract in picks:
            body, rows = await self._candles(target, contract, strict=True)
            if not rows:
                continue
            paths = await asyncio.to_thread(pack, target.name, [body], self._out(), MAX_ZIP_BYTES, "test")
            entry = await self._deliver(paths[0], keep=False)
            first, last = _span(body)
            self.state["test"] = {"status": "passed", "at": int(self.clock()), "target": target.label(),
                                  "contract": contract.symbol or contract.key, "rows": rows, "first": first,
                                  "last": last, "file": entry, "contracts": len(contracts)}
            return
        raise Paused(f"Upstox answered, but served no candle for {len(picks)} contracts of {target.label()}.")

    async def _run_job(self) -> None:
        self.step = "Listing the expiries Upstox serves"
        for set_id in SET_ORDER:  # 1. the expiries of each chosen set
            if set_id not in self.state["sets"] or set_id in self.state["listed"]:
                continue
            fs = SETS[set_id]
            found = [t for und in fs.unds for t in targets_for(fs, und, await self._expiries(und))]
            known = {t["set"] + t["und"] + t["kind"] + t["expiry"] for t in self.state["plan"]}
            self.state["plan"] += [t.as_dict() for t in sorted(found, key=lambda t: (t.expiry, t.und))
                                   if t.set_id + t.und + t.kind + t.expiry.isoformat() not in known]
            self.state["listed"].append(set_id)
            self._save()
        plan = self._plan()
        for i, target in enumerate(plan, 1):  # 2. every expiry's contracts, so the work left is known
            if self._info(target)["state"] not in DONE:
                self.step = f"Listing the contracts of each expiry: {i} of {len(plan)}"
                await self._contracts(target)
        self.step = ""
        for target in self._plan():  # 3. each expiry's candles, packed and saved
            if self._info(target)["state"] not in DONE:
                await self._fetch(target)

    async def _fetch(self, target: Target) -> None:
        contracts = await self._contracts(target)
        info = self._info(target)
        work = self._work(target)
        info["state"] = "fetching"
        info["done"] = sum(1 for _ in work.glob("c*.csv.gz"))
        for i, contract in enumerate(contracts):
            path = work / f"c{i:04d}.csv.gz"
            if path.exists():
                continue
            body, rows = await self._candles(target, contract)
            await asyncio.to_thread(_write_gz, path, body)
            info["done"] += 1
            info["rows"] += rows
            self._save()
        paths = await asyncio.to_thread(lambda: pack(target.name, _bodies(work, len(contracts)), self._out()))
        for path in paths:
            await self._deliver(path)
        info["state"], info["parts"] = ("saved" if paths else "empty"), len(paths)
        shutil.rmtree(work, ignore_errors=True)
        self._save()

    # ----- the screen -----------------------------------------------------------------------------
    def view(self) -> dict[str, Any]:
        now = self.clock()
        plan = self._plan()
        done = sum(1 for t in plan if self._info(t)["state"] in DONE)
        current = next((t for t in plan if self._info(t)["state"] not in DONE), None)
        info = self._info(current) if current is not None else {}
        listed = all(s in self.state["listed"] for s in self.state["sets"])
        left, unknown = self._left(plan)
        token = self._token(now) if self.store is not None else ""
        status, reason = (self.live["status"], self.live["reason"]) if self.running else (
            self.state["status"], self.state["reason"])
        return {
            "type": "expired", "now": int(now), "running": self.running, "mode": self.mode, "stopping": self._halt,
            "status": status, "reason": reason, "line": self.line(), "sets": list(self.state["sets"]),
            "choices": [{"id": s, "label": SETS[s].label} for s in SET_ORDER], "expiries": len(plan),
            "listed": listed, "expiry_n": min(done + 1, len(plan)) if current else done,
            "target": current.label() if current else "", "contracts": info.get("contracts"),
            "contracts_done": info.get("done", 0), "requests": self.state["requests"], "bytes": self.state["bytes"],
            "requests_left": left, "unknown_expiries": unknown, "minutes_left": round(left * SPAN_SEC / MAX_IN_SPAN
                                                                                       / 60),
            "skipped": self.state["skipped"], "errors": self.state["errors"][-5:], "test": self.state["test"],
            "files": self.state["files"][-FILES_SHOWN:], "files_total": len(self.state["files"]),
            "files_bytes": sum(f["bytes"] for f in self.state["files"]),
            "folder": f"Download/{FOLDER}" if self.saver is not None or self.root is None else str(self._out()),
            "login": bool(token), "blocked_until": blocked_until(now)}

    def _left(self, plan: list[Target]) -> tuple[int, int]:
        left = unknown = 0
        for t in plan:
            info = self._info(t)
            if info["state"] in DONE:
                continue
            if info["contracts"] is None:
                unknown += 1
                continue
            left += (info["contracts"] - info["done"]) * len(t.chunks())
        return left, unknown

    def line(self) -> str:
        """The progress line: the screen's and the app notification's."""
        if self.running and self.step:
            return self.step + "..."
        plan = self._plan()
        if not plan:
            return ""
        current = next((t for t in plan if self._info(t)["state"] not in DONE), None)
        more = "" if all(s in self.state["listed"] for s in self.state["sets"]) else "+"
        if current is None:
            return f"All {len(plan)} expiries done; {len(self.state['files'])} files saved."
        n = 1 + sum(1 for t in plan if self._info(t)["state"] in DONE)
        info = self._info(current)
        count = "?" if info["contracts"] is None else str(info["contracts"])
        return f"Expiry {n} of {len(plan)}{more}: {current.label()}, contracts done {info['done']} of {count}"
