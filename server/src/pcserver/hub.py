"""In-process pub/sub for SSE streams. `publish` is safe from any thread."""

from __future__ import annotations

import asyncio
import contextlib
import json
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
    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue[HubEvent]]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, channel: str) -> asyncio.Queue[HubEvent]:
        q: asyncio.Queue[HubEvent] = asyncio.Queue(maxsize=1000)
        self._subs.setdefault(channel, set()).add(q)
        return q

    def unsubscribe(self, channel: str, q: asyncio.Queue[HubEvent]) -> None:
        subs = self._subs.get(channel)
        if subs:
            subs.discard(q)
            if not subs:
                del self._subs[channel]

    def subscribers(self, channel: str) -> int:
        return len(self._subs.get(channel, ()))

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
        for q in list(self._subs.get(channel, ())):
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(ev)
