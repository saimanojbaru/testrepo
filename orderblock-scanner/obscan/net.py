"""Minimal HTTP helpers on the standard library, so the engine runs anywhere Python runs
(including inside the Android app, where heavy client libraries are not available)."""

from __future__ import annotations

import gzip
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any, Protocol

USER_AGENT = "obscan/0.7"
TIMEOUT_SEC = 30
RETRY_STATUS = (429, 500, 502, 503, 504)  # rate limits and server hiccups are worth a second try
RETRY_WAITS = (0.5, 1.5)                  # seconds before the 2nd and 3rd attempt of a GET
MAX_RETRY_AFTER = 5.0                     # never sleep longer than this on the server's say-so


class BrokerError(RuntimeError):
    """A broker or service answered with an error (message is safe to show the user)."""


class Http(Protocol):
    def get(self, url: str, headers: dict[str, str] | None = None) -> bytes: ...

    def post(self, url: str, data: dict[str, str] | bytes, headers: dict[str, str] | None = None) -> bytes: ...


class UrllibHttp:
    """GETs are retried twice on a rate limit, a 5xx or a dropped connection (honouring a short
    ``Retry-After``); POSTs never are, because a login code can only be exchanged once. ``retry_waits=()`` makes
    one attempt only, for a caller that backs off by itself (the expired-history job)."""

    def __init__(self, timeout: float = TIMEOUT_SEC, sleep: Callable[[float], None] = time.sleep,
                 retry_waits: tuple[float, ...] = RETRY_WAITS) -> None:
        self.timeout = timeout
        self.sleep = sleep
        self.retry_waits = retry_waits

    def get(self, url: str, headers: dict[str, str] | None = None) -> bytes:
        for wait in (*self.retry_waits, None):
            try:
                return self._send(urllib.request.Request(url, headers=self._headers(headers)))
            except BrokerError as exc:
                cause = exc.__cause__
                status = cause.code if isinstance(cause, urllib.error.HTTPError) else None
                retryable = status in RETRY_STATUS or (status is None and cause is not None)
                if wait is None or not retryable:
                    raise
                self.sleep(_retry_after(cause) or wait)
        raise AssertionError("unreachable")  # pragma: no cover

    def post(self, url: str, data: dict[str, str] | bytes, headers: dict[str, str] | None = None) -> bytes:
        hdrs = self._headers(headers)
        if isinstance(data, dict):
            body = urllib.parse.urlencode(data).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else:
            body = data
        return self._send(urllib.request.Request(url, data=body, headers=hdrs, method="POST"))

    def _headers(self, headers: dict[str, str] | None) -> dict[str, str]:
        return {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip", **(headers or {})}

    def _send(self, req: urllib.request.Request) -> bytes:
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return raw
        except urllib.error.HTTPError as exc:
            raise BrokerError(f"{req.full_url.split('?')[0]} -> HTTP {exc.code}: {_error_text(exc)}") from exc
        except urllib.error.URLError as exc:
            raise BrokerError(f"cannot reach {urllib.parse.urlsplit(req.full_url).netloc}: {exc.reason}") from exc
        except (TimeoutError, OSError, http.client.HTTPException) as exc:  # read timeouts, resets
            host = urllib.parse.urlsplit(req.full_url).netloc
            raise BrokerError(f"{host} did not answer properly: {type(exc).__name__} {exc}") from exc


def _retry_after(exc: BaseException | None) -> float | None:
    if not isinstance(exc, urllib.error.HTTPError) or exc.headers is None:
        return None
    try:
        return min(float(exc.headers.get("Retry-After", "")), MAX_RETRY_AFTER)
    except ValueError:
        return None


def _error_text(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read()
        if exc.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        payload = json.loads(body)
    except (ValueError, OSError):
        return exc.reason or "error"
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if errors and isinstance(errors, list):
        return "; ".join(str(e.get("message", e)) for e in errors if isinstance(e, dict)) or str(errors)
    if isinstance(payload, dict):
        return str(payload.get("message") or payload.get("error_type") or payload)
    return str(payload)


def get_json(http: Http, url: str, headers: dict[str, str] | None = None) -> Any:
    raw = http.get(url, headers)
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise BrokerError(f"{url.split('?')[0]} returned non-JSON data") from exc
