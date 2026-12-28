"""Entry points for the Android app (called from Kotlin through Chaquopy).

The scanner runs on an asyncio loop in a background thread inside the app's foreground
service. The WebView talks to it through ``request`` (the same routes as the desktop HTTP API)
and receives live pushes through ``listener.onMessage``; alerts also go to
``listener.onAlert`` so the app can raise system notifications.

``listener`` is any object with ``onMessage(str)``, ``onAlert(str)`` and ``onStatus(str)``; when
it also has ``seal(str)`` and ``open(str)`` (the app's Keystore vault), secrets are sealed at rest.

``login_needed`` serves the app's Auto-run (0.22.0): from 08:30 to 09:07 on a session day it asks whether the feed's
broker needs a fresh login, and reminds the user once. It only reads the saved settings.

``listener.saveDownload(path, name)`` (0.25.0), when the app has it, copies a finished zip of the expired-history tool
to Download/upstox_expired. ``busy`` keeps Auto-run's "Stop after 15:45" from stopping the app while that tool runs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

from .controller import ApiError, Controller
from .guide import with_plain
from .settings import BROKERS, Settings, SettingsStore, token_fresh
from .telegram import routed_to

log = logging.getLogger(__name__)
REQUEST_TIMEOUT_SEC = 90  # a broker login exchange can take a while on a slow network
START_TIMEOUT_SEC = 30


class MobileHost:
    def __init__(self, files_dir: str, listener: Any) -> None:
        self.listener = listener
        sealer = listener if hasattr(listener, "seal") and hasattr(listener, "open") else None
        self.controller = Controller(store=SettingsStore(Path(files_dir) / "settings.json", sealer=sealer),
                                     news_mode="settings")
        self.controller.sinks.append(self._on_alert)
        if hasattr(listener, "saveDownload"):
            self.controller.expired.saver = listener.saveDownload
        self.loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._queue: asyncio.Queue[str] | None = None
        self._forwarder: asyncio.Task[None] | None = None
        self._thread = threading.Thread(target=self._run, name="obscan-engine", daemon=True)

    # ----- lifecycle -------------------------------------------------------------------------
    def start(self) -> None:
        self._thread.start()
        if not self._ready.wait(START_TIMEOUT_SEC):
            raise RuntimeError("engine did not start")

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._start())
        finally:
            self._ready.set()
        self.loop.run_forever()
        self.loop.close()

    async def _start(self) -> None:
        try:
            await self.controller.start()
        finally:
            # Started once the engine's tasks exist, before their first step: the warm-up can take
            # longer than the app waits on a slow phone. Requests made meanwhile wait for the loop
            # (up to REQUEST_TIMEOUT_SEC) and the status line says "warming up".
            self._ready.set()

    def stop(self) -> None:
        if not self._thread.is_alive():
            return
        asyncio.run_coroutine_threadsafe(self._shutdown(), self.loop).result(START_TIMEOUT_SEC)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=START_TIMEOUT_SEC)

    async def _shutdown(self) -> None:
        self._set_foreground(False)
        await self.controller.stop()
        leftovers = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        for task in leftovers:
            task.cancel()
        await asyncio.gather(*leftovers, return_exceptions=True)

    # ----- calls from the WebView bridge (any thread) ----------------------------------------
    def request(self, method: str, path: str, body: str | None = None) -> str:
        """Returns ``{"status": int, "body": ...}`` as JSON, mirroring an HTTP response."""
        try:
            payload = json.loads(body) if body else None
            if payload is not None and not isinstance(payload, dict):
                raise ApiError(400, "body must be a JSON object")
            future = asyncio.run_coroutine_threadsafe(self.controller.dispatch(method.upper(), path, payload),
                                                      self.loop)
            return json.dumps({"status": 200, "body": future.result(REQUEST_TIMEOUT_SEC)})
        except ApiError as exc:
            return json.dumps({"status": exc.status, "body": {"detail": exc.message}})
        except ValueError:
            return json.dumps({"status": 400, "body": {"detail": "body must be JSON"}})
        except TimeoutError:
            return json.dumps({"status": 504, "body": {"detail": "the engine took too long to answer"}})

    def set_foreground(self, visible: bool) -> None:
        """Stream live updates to the screen only while it is visible (saves battery)."""
        self.loop.call_soon_threadsafe(self._set_foreground, bool(visible))

    def status_line(self) -> str:
        rt = self.controller.runtime
        if rt is None:
            return "starting"
        problem = rt.error or rt.feed_error
        line = f"{rt.feed.name}: {rt.status}" + (f" - {problem}" if problem else "")
        expired = self.controller.expired
        if expired.running:
            line += " · expired history: " + (expired.line() or expired.live["status"] or "starting")
        return line

    def login_needed(self, now: float) -> str:
        """The broker whose token expired overnight, if the feed uses one; read on the engine's loop."""
        store = self.controller.store

        async def check() -> str:
            return broker_to_log_in(store.load(), now) if store is not None else ""

        return asyncio.run_coroutine_threadsafe(check(), self.loop).result(REQUEST_TIMEOUT_SEC)

    # ----- loop-thread internals ---------------------------------------------------------------
    def _set_foreground(self, visible: bool) -> None:
        if visible and self._queue is None:
            self._queue = self.controller.hub.register()
            self._forwarder = self.loop.create_task(self._forward(self._queue))
        elif not visible and self._queue is not None:
            self.controller.hub.unregister(self._queue)
            if self._forwarder is not None:
                self._forwarder.cancel()
            self._queue, self._forwarder = None, None

    async def _forward(self, queue: asyncio.Queue[str]) -> None:
        while True:
            text = await queue.get()
            try:
                self.listener.onMessage(text)
            except Exception:  # the WebView may be gone; keep the engine running
                log.exception("push to screen failed")

    def _on_alert(self, alert: dict[str, Any]) -> None:
        if not routed_to(alert, "phone"):
            return  # the priority router held it back; the app's list still shows it, with the reason
        if alert.get("practice"):
            alert = {**alert, "text": f"[Practice] {alert['text']}"}
        try:  # the notification leads with the plan in plain words (Buy idea / Sell idea)
            self.listener.onAlert(json.dumps(with_plain(alert)))
        except Exception:
            log.exception("notification failed")


def broker_to_log_in(settings: Settings, now: float) -> str:
    """``"upstox"`` or ``"kite"`` when the feed is that broker and its token is not from after the last nightly reset;
    ``""`` for the simulator or a fresh token. A login is the user's own: no app may make it for them."""
    if settings.feed not in BROKERS:
        return ""
    return "" if token_fresh(settings.auth(settings.feed), settings.feed, now) else settings.feed


_host: MobileHost | None = None


def start(files_dir: str, listener: Any) -> None:
    global _host
    if _host is not None:
        return
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    host = MobileHost(files_dir, listener)
    host.start()
    _host = host


def request(method: str, path: str, body: str | None = None) -> str:
    if _host is None:
        return json.dumps({"status": 503, "body": {"detail": "engine not started"}})
    return _host.request(method, path, body)


def set_foreground(visible: bool) -> None:
    if _host is not None:
        _host.set_foreground(visible)


def status_line() -> str:
    return _host.status_line() if _host is not None else "stopped"


def busy() -> bool:
    """True while the expired-history tool runs (or waits to carry on): the app must not stop for the night."""
    return _host is not None and _host.controller.expired.running


def login_needed() -> str:
    """For the app's 08:30 login reminder: the broker to log in to before the session, or ``""``."""
    if _host is None:
        return ""
    try:
        return _host.login_needed(time.time())
    except Exception:  # a reminder is a courtesy: it never stops the engine
        log.exception("login check failed")
        return ""


def stop() -> None:
    global _host
    if _host is not None:
        _host.stop()
        _host = None
