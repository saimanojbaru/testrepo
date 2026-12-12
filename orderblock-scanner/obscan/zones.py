"""Zone lifecycle: FRESH -> TESTED -> PARTIAL -> BROKEN, tracked on 1-minute closes.

Mitigation is gradual. A wick into the zone is a test; trading through its midpoint
(the "mean threshold") is a partial mitigation; only a *close* beyond the distal edge
breaks it. Each change rescores the zone, so the freshness factor decays with use.
"""

from __future__ import annotations

from collections import deque
from dataclasses import replace

from .config import ScannerConfig
from .models import Bar, Direction, Zone, ZoneEvent, ZoneState
from .scoring import rescore


class ZoneBook:
    def __init__(self, cfg: ScannerConfig) -> None:
        self.cfg = cfg
        self._active: dict[str, Zone] = {}
        self._born_at: dict[str, int] = {}
        self._inside: set[str] = set()
        self._seen: set[str] = set()
        self._bars = 0
        self.broken: deque[Zone] = deque(maxlen=cfg.keep_broken_zones)

    def active(self) -> list[Zone]:
        return list(self._active.values())

    def for_display(self) -> list[Zone]:
        return self.active() + list(self.broken)

    def add(self, zone: Zone) -> list[ZoneEvent]:
        if zone.id in self._seen:
            return []
        self._seen.add(zone.id)
        self._active[zone.id] = zone
        self._born_at[zone.id] = self._bars
        return [ZoneEvent("created", zone, zone.created_time)]

    def on_bar(self, bar: Bar) -> list[ZoneEvent]:
        """Advance every zone that existed before ``bar`` opened."""
        self._bars += 1
        events: list[ZoneEvent] = []
        for zone in list(self._active.values()):
            if zone.created_time > bar.start:
                continue
            if self._expired(zone):
                events.append(self._retire(zone, "expired", bar.end))
                continue
            events.extend(self._advance(zone, bar))
        return events

    def _expired(self, zone: Zone) -> bool:
        age_in_minutes = self._bars - self._born_at[zone.id]
        return age_in_minutes > self.cfg.zone_max_age_bars * zone.tf

    def _advance(self, zone: Zone, bar: Bar) -> list[ZoneEvent]:
        bull = zone.direction is Direction.BULL
        if (bull and bar.close < zone.bottom) or (not bull and bar.close > zone.top):
            broken = rescore(replace(zone, state=ZoneState.BROKEN, broken_time=bar.end,
                                     last_change_time=bar.end), self.cfg.weights)
            return [self._retire(broken, "broken", bar.end)]
        reach = bar.low if bull else bar.high
        touching = reach <= zone.top if bull else reach >= zone.bottom
        if not touching:
            self._inside.discard(zone.id)
            return []
        deep = reach <= zone.mid if bull else reach >= zone.mid
        target = ZoneState.PARTIAL if deep else ZoneState.TESTED
        new_state = target if target.rank > zone.state.rank else zone.state
        new_touch = zone.id not in self._inside
        self._inside.add(zone.id)
        if not new_touch and new_state is zone.state:
            return []
        updated = rescore(replace(
            zone,
            state=new_state,
            touches=zone.touches + (1 if new_touch else 0),
            last_change_time=bar.end,
        ), self.cfg.weights)
        self._active[zone.id] = updated
        events = []
        if new_touch:
            events.append(ZoneEvent("touched", updated, bar.end))
        if new_state is ZoneState.PARTIAL and zone.state is not ZoneState.PARTIAL:
            events.append(ZoneEvent("partial", updated, bar.end))
        return events

    def _retire(self, zone: Zone, kind: str, ts: int) -> ZoneEvent:
        self._active.pop(zone.id, None)
        self._born_at.pop(zone.id, None)
        self._inside.discard(zone.id)
        if kind == "broken":
            self.broken.append(zone)
        return ZoneEvent(kind, zone, ts)
