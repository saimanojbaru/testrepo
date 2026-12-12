"""Network fakes: no test touches the internet."""

from __future__ import annotations

import gzip
import json
import threading
from typing import Any

from obscan.net import BrokerError


class FakeHttp:
    """Answers by the first matching URL fragment; records every call."""

    def __init__(self, routes: dict[str, Any] | None = None) -> None:
        self.routes = routes or {}
        self.calls: list[tuple[str, str, Any, dict[str, str]]] = []

    def _answer(self, method: str, url: str, data: Any, headers: dict[str, str] | None) -> bytes:
        self.calls.append((method, url, data, headers or {}))
        for fragment, answer in self.routes.items():
            if fragment in url:
                if isinstance(answer, Exception):
                    raise answer
                value = answer(url, data) if callable(answer) else answer
                if isinstance(value, bytes):
                    return value
                return json.dumps(value).encode()
        raise BrokerError(f"no fake route for {url}")

    def get(self, url: str, headers: dict[str, str] | None = None) -> bytes:
        return self._answer("GET", url, None, headers)

    def post(self, url: str, data: Any, headers: dict[str, str] | None = None) -> bytes:
        return self._answer("POST", url, data, headers)


def gz_json(value: Any) -> bytes:
    return gzip.compress(json.dumps(value).encode())


class FakeSocket:
    """Stands in for websocket.WebSocketApp: on run_forever it opens, delivers frames, then
    blocks until closed (as a live socket would)."""

    instances: list[FakeSocket] = []

    def __init__(self, url, header, on_open, on_message, on_error, on_close, frames=()) -> None:
        self.url, self.header = url, header
        self.on_open, self.on_message, self.on_error, self.on_close = on_open, on_message, on_error, on_close
        self.frames = list(frames)
        self.sent: list[tuple[Any, int]] = []
        self._closed = threading.Event()
        FakeSocket.instances.append(self)

    def send(self, data, opcode=0x1) -> None:
        self.sent.append((data, opcode))

    def run_forever(self, ping_interval=None, ping_timeout=None) -> None:
        self.on_open(self)
        for frame in self.frames:
            self.on_message(self, frame)
        self._closed.wait(5)
        self.on_close(self, 1000, "closed")

    def close(self) -> None:
        self._closed.set()


def socket_factory(frames):
    def factory(url, header, on_open, on_message, on_error, on_close):
        return FakeSocket(url, header, on_open, on_message, on_error, on_close, frames)

    return factory
