"""In-process pub/sub for SSE streams. `publish` is safe from any thread."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

PARENTS = "parents"


def device_channel(device_id: str) -> str:
    return f"device:{device_id}"


@dataclass(frozen=True)
class HubEvent:
    event: str
    data: dict[str, Any]

    def sse(self) -> str:
        return f"event: {self.event}\ndata: {json.dumps(self.data, separators=(',', ':'), default=str)}\n\n"


class Hub:
    def __init__(self, on_drop: Callable[[str], None] | None = None) -> None:
        self._subs: dict[str, set[asyncio.Queue[HubEvent]]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()
        self._on_drop = on_drop

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, channel: str) -> asyncio.Queue[HubEvent]:
        q: asyncio.Queue[HubEvent] = asyncio.Queue(maxsize=1000)
        with self._lock:
            self._subs.setdefault(channel, set()).add(q)
        return q

    def unsubscribe(self, channel: str, q: asyncio.Queue[HubEvent]) -> None:
        with self._lock:
            subs = self._subs.get(channel)
            if subs:
                subs.discard(q)
                if not subs:
                    del self._subs[channel]

    def subscribers(self, channel: str) -> int:
        with self._lock:
            return len(self._subs.get(channel, ()))

    def connection_counts(self) -> tuple[int, int]:
        """Return (parents_subscribers, device_subscribers)."""
        with self._lock:
            parents = len(self._subs.get(PARENTS, ()))
            devices = sum(len(qs) for ch, qs in self._subs.items() if ch.startswith("device:"))
        return parents, devices

    def publish(self, channel: str, event: str, data: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        ev = HubEvent(event, data)
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._deliver(channel, ev)
        else:
            loop.call_soon_threadsafe(self._deliver, channel, ev)

    def _deliver(self, channel: str, ev: HubEvent) -> None:
        with self._lock:
            queues = list(self._subs.get(channel, ()))
        for q in queues:
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                if self._on_drop is not None:
                    self._on_drop(PARENTS if channel == PARENTS else "device")
