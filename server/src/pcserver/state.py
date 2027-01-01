from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from .clock import Clock
from .config import Config
from .hub import Hub

if TYPE_CHECKING:
    from .llm.service import LlmService
    from .metrics import Metrics
    from .push.sender import PushService
    from .rules.engine import RuleSet


RULES_TTL = 30.0


@dataclass
class AppState:
    config: Config
    clock: Clock
    engine: Engine
    sessions: sessionmaker[Session]
    hub: Hub
    llm: LlmService
    push: PushService
    metrics: Metrics
    sse_ping_seconds: float = 25.0
    _rules: tuple[int, float, RuleSet] | None = None
    rules_version: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)
    tasks: set[asyncio.Task[Any]] = field(default_factory=set)

    def invalidate_rules(self) -> None:
        with self.lock:
            self.rules_version += 1
            self._rules = None

    def cached_rules(self) -> RuleSet | None:
        # The TTL catches changes made by `pc-admin` in another process.
        r = self._rules
        if r and r[0] == self.rules_version and time.monotonic() - r[1] < RULES_TTL:
            return r[2]
        return None

    def store_rules(self, version: int, rules: RuleSet) -> None:
        with self.lock:
            if version == self.rules_version:
                self._rules = (version, time.monotonic(), rules)

    def spawn(self, coro: Any) -> asyncio.Task[Any]:
        t = asyncio.ensure_future(coro)
        self.tasks.add(t)
        t.add_done_callback(_done)
        t.add_done_callback(self.tasks.discard)
        return t


def _done(t: asyncio.Task[Any]) -> None:
    # Mark the exception as retrieved: callers log failures themselves.
    if not t.cancelled():
        t.exception()


def get_state(request: Request) -> AppState:
    return request.app.state.pc


def get_db(request: Request) -> Iterator[Session]:
    st: AppState = request.app.state.pc
    s = st.sessions()
    try:
        yield s
        s.commit()
    except BaseException:
        s.rollback()
        raise
    finally:
        s.close()
