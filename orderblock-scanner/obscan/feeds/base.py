"""Feed contract. A feed supplies warm-up history and then a live stream of events."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

from ..models import Bar, Heartbeat, Tick

FeedEvent = Tick | Bar | Heartbeat


class Feed(Protocol):
    name: str
    symbols: list[str]
    #: True when the feed has no clock of its own and the server must inject heartbeats
    #: from wall-clock time (live broker feeds). Simulated/replay feeds emit their own.
    needs_wall_clock: bool

    async def history(self) -> list[Bar]:
        """Closed 1-minute bars to warm the engine up (ATR, swings, previous-day levels)."""
        ...

    def stream(self) -> AsyncIterator[FeedEvent]:
        """Live events, in time order."""
        ...

    async def close(self) -> None:
        ...
