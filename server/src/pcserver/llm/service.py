"""LLM step: cache, shared in-flight calls, wait budget, late answers."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from ..db import session_scope
from ..models import Device, Kid, LlmAnswer
from ..rules import timeutil
from ..rules.service import get_settings, tz_of
from ..security import sha256
from ..subjects import SubjectInfo
from .client import LlmDecision
from .context import age_on, build_payload
from .prompt import PROMPT_VERSION

if TYPE_CHECKING:
    from ..state import AppState

log = logging.getLogger(__name__)


class DecisionClient(Protocol):
    model: str

    async def decide(self, payload: dict[str, Any]) -> LlmDecision: ...


@dataclass
class LlmResult:
    decision: str
    kid_reason: str
    parent_note: str
    expires_at: datetime
    cache_hit: bool
    model: str
    latency_ms: int


class LlmUnavailable(Exception):
    pass


class LlmFailed(Exception):
    pass


Key = tuple[str, str, str]  # (kid_id, cache key, instructions hash)

# Apps: one answer per window title (a chat app shows many conversations), at most this many
# titles per app, kid and day. After that, one answer for the app without title.
MAX_TITLES_PER_APP = 30


def normalize_title(title: str) -> str:
    """Same key for titles that differ only in case, spaces or counters ("Inbox (3)")."""
    t = re.sub(r"\d+", "#", title.lower())
    return " ".join(t.split())[:200]


def title_key(subject: SubjectInfo) -> str | None:
    if subject.kind != "app" or not subject.window_title:
        return None
    t = normalize_title(subject.window_title)
    return f"{subject.key}#{t}" if t else None


class LlmService:
    def __init__(self, client: DecisionClient | None, max_concurrency: int = 4) -> None:
        self.client = client
        self.inflight: dict[Key, asyncio.Task[LlmResult]] = {}
        self.pending: set[Key] = set()
        self._sem: asyncio.Semaphore | None = None
        self._max = max_concurrency

    @property
    def configured(self) -> bool:
        return self.client is not None

    def _instructions_hash(self, kid: Kid, global_instructions: str, today: Any) -> str:
        model = self.client.model if self.client else ""
        parts = [
            PROMPT_VERSION,
            model,
            str(age_on(kid.birthdate, today)),
            kid.instructions or "",
            global_instructions,
        ]
        return sha256("\x1f".join(parts))

    async def decide(
        self, st: AppState, kid_id: str, subject: SubjectInfo, groups: list[str]
    ) -> LlmResult | None:
        """Cached or fresh answer; None when the LLM did not answer within the wait budget or failed."""
        if self.client is None:
            raise LlmUnavailable

        def prepare() -> tuple[LlmResult | None, Key, dict[str, Any], datetime, float]:
            now = st.clock.now()
            with session_scope(st.sessions) as db:
                kid = db.get(Kid, kid_id)
                if kid is None:
                    raise LlmUnavailable
                settings = get_settings(db)
                tz = tz_of(db)
                ih = self._instructions_hash(kid, settings.global_instructions, now.astimezone(tz).date())

                def cached(cache_key: str) -> LlmAnswer | None:
                    row = db.scalar(
                        select(LlmAnswer).where(
                            LlmAnswer.kid_id == kid_id,
                            LlmAnswer.subject_key == cache_key,
                            LlmAnswer.instructions_hash == ih,
                        )
                    )
                    return row if row is not None and row.expires_at > now else None

                cache_key = title_key(subject) or subject.key
                row = cached(cache_key)
                if row is None and cache_key != subject.key:
                    titles = db.scalar(
                        select(func.count())
                        .select_from(LlmAnswer)
                        .where(
                            LlmAnswer.kid_id == kid_id,
                            LlmAnswer.subject_key.startswith(subject.key + "#", autoescape=True),
                            LlmAnswer.instructions_hash == ih,
                            LlmAnswer.expires_at > now,
                        )
                    )
                    if (titles or 0) >= MAX_TITLES_PER_APP:
                        cache_key = subject.key
                        row = cached(cache_key)
                key: Key = (kid_id, cache_key, ih)
                if row is not None:
                    hit = LlmResult(
                        row.decision,
                        row.kid_reason,
                        row.parent_note,
                        row.expires_at,
                        True,
                        row.model,
                        row.latency_ms,
                    )
                    return hit, key, {}, row.expires_at, 0
                payload = build_payload(db, kid, subject, groups, settings.global_instructions, now, tz)
                return (
                    None,
                    key,
                    payload,
                    timeutil.next_local_midnight(now, tz),
                    float(settings.llm_wait_seconds),
                )

        hit, key, payload, expires, wait = await run_in_threadpool(prepare)
        if hit is not None:
            return hit
        task = self.inflight.get(key)
        if task is None:
            task = st.spawn(self._run(st, key, subject.key, payload, expires))
            self.inflight[key] = task
        try:
            return await asyncio.wait_for(asyncio.shield(task), wait)
        except TimeoutError:
            self.pending.add(key)
            return None
        except Exception as e:
            log.warning("LLM call failed: %s", type(e).__name__)
            raise LlmFailed from e

    async def _run(
        self, st: AppState, key: Key, subject_key: str, payload: dict[str, Any], expires: datetime
    ) -> LlmResult:
        assert self.client is not None
        if self._sem is None:
            self._sem = asyncio.Semaphore(self._max)
        try:
            async with self._sem:
                d = await self.client.decide(payload)

            def store() -> list[str]:
                with session_scope(st.sessions) as db:
                    kid_id, cache_key, ih = key
                    row = db.scalar(
                        select(LlmAnswer).where(
                            LlmAnswer.kid_id == kid_id,
                            LlmAnswer.subject_key == cache_key,
                            LlmAnswer.instructions_hash == ih,
                        )
                    )
                    if row is None:
                        row = LlmAnswer(kid_id=kid_id, subject_key=cache_key, instructions_hash=ih)
                        db.add(row)
                    row.decision = d.decision
                    row.kid_reason = d.kid_reason
                    row.parent_note = d.parent_note
                    row.model = d.model
                    row.latency_ms = d.latency_ms
                    row.created_at = st.clock.now()
                    row.expires_at = expires
                    return list(
                        db.scalars(
                            select(Device.id).where(Device.kid_id == kid_id, Device.revoked_at.is_(None))
                        )
                    )

            device_ids = await run_in_threadpool(store)
            if key in self.pending:
                self.pending.discard(key)
                for did in device_ids:
                    st.hub.publish(f"device:{did}", "invalidate_cache", {"keys": [subject_key]})
            return LlmResult(d.decision, d.kid_reason, d.parent_note, expires, False, d.model, d.latency_ms)
        except Exception:
            self.pending.discard(key)
            raise
        finally:
            self.inflight.pop(key, None)
