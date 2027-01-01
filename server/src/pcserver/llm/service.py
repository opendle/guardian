"""LLM step: cache, shared in-flight calls, wait budget, late answers."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from sqlalchemy import func, select, update
from starlette.concurrency import run_in_threadpool

from ..api.common import publish_devices
from ..db import session_scope
from ..models import Device, Kid, LlmAnswer, Settings
from ..rules import timeutil
from ..rules.service import get_settings, tz_of
from ..security import sha256
from ..subjects import SubjectInfo
from .client import LlmDecision, LlmError, LlmUsage, preferences_for_review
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
        self._memory_locks: dict[str, asyncio.Lock] = {}

    @property
    def configured(self) -> bool:
        return self.client is not None

    def _instructions_hash(
        self, kid: Kid, global_instructions: str, global_learned_summary: str, today: Any
    ) -> str:
        model = self.client.model if self.client else ""
        parts = [
            PROMPT_VERSION,
            model,
            str(age_on(kid.birthdate, today)),
            kid.instructions or "",
            kid.learned_summary or "",
            global_instructions,
            global_learned_summary,
        ]
        return sha256("\x1f".join(parts))

    async def decide(
        self, st: AppState, kid_id: str, subject: SubjectInfo, groups: list[str]
    ) -> LlmResult | None:
        """Cached or fresh answer; None when the LLM did not answer within the wait budget or failed."""
        if self.client is None:
            raise LlmUnavailable

        def prepare() -> tuple[LlmResult | None, Key, str, dict[str, Any], datetime, float]:
            now = st.clock.now()
            with session_scope(st.sessions) as db:
                kid = db.get(Kid, kid_id)
                if kid is None:
                    raise LlmUnavailable
                kid_name = kid.name
                settings = get_settings(db)
                tz = tz_of(db)
                ih = self._instructions_hash(
                    kid, settings.global_instructions, settings.learned_summary, now.astimezone(tz).date()
                )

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
                    return hit, key, kid_name, {}, row.expires_at, 0
                payload = build_payload(
                    db,
                    kid,
                    subject,
                    groups,
                    settings.global_instructions,
                    now,
                    tz,
                    settings.learned_summary,
                )
                return (
                    None,
                    key,
                    kid_name,
                    payload,
                    timeutil.next_local_midnight(now, tz),
                    float(settings.llm_wait_seconds),
                )

        hit, key, kid_name, payload, expires, wait = await run_in_threadpool(prepare)
        if hit is not None:
            st.metrics.record_llm_request(kid_name, "decide", "cache_hit")
            return hit
        task = self.inflight.get(key)
        if task is None:
            task = st.spawn(self._run(st, key, kid_name, subject.key, payload, expires))
            self.inflight[key] = task
        try:
            return await asyncio.wait_for(asyncio.shield(task), wait)
        except TimeoutError:
            self.pending.add(key)
            st.metrics.record_llm_request(kid_name, "decide", "timeout")
            return None
        except Exception as e:
            log.warning("LLM call failed: %s", type(e).__name__)
            raise LlmFailed from e

    async def _run(
        self,
        st: AppState,
        key: Key,
        kid_name: str,
        subject_key: str,
        payload: dict[str, Any],
        expires: datetime,
    ) -> LlmResult:
        assert self.client is not None
        if self._sem is None:
            self._sem = asyncio.Semaphore(self._max)
        try:
            async with self._sem:
                t0 = time.monotonic()
                try:
                    d = await self.client.decide(payload)
                except (LlmError, json.JSONDecodeError):
                    st.metrics.record_llm_request(kid_name, "decide", "parse_error", time.monotonic() - t0)
                    raise
                except Exception:
                    st.metrics.record_llm_request(kid_name, "decide", "error", time.monotonic() - t0)
                    raise
                st.metrics.record_llm_request(kid_name, "decide", "ok", time.monotonic() - t0)
                st.metrics.record_llm_tokens(
                    kid_name, "decide", d.model or self.client.model or "unknown", d.usage
                )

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
                publish_devices(st, device_ids, "invalidate_cache", {"keys": [subject_key]})
            return LlmResult(d.decision, d.kid_reason, d.parent_note, expires, False, d.model, d.latency_ms)
        except Exception:
            self.pending.discard(key)
            raise
        finally:
            self.inflight.pop(key, None)

    async def learn_from_decision(
        self,
        st: AppState,
        *,
        all_kids: bool,
        kid_ids: list[str],
        event: dict[str, Any],
    ) -> None:
        """Learn from a parent's explanation. A temporary grant alone sets no precedent."""
        summarizer = getattr(self.client, "summarize_memory", None)
        with_usage = getattr(self.client, "summarize_memory_with_usage", None)
        reason = (event.get("parent_reason") or "").strip()
        if (
            (not callable(summarizer) and not callable(with_usage))
            or not reason
            or event.get("outcome") == "always_allowed"
        ):
            return
        feedback = {"outcome": event["outcome"], "parent_reason": reason}
        targets: list[tuple[str, str | None]] = [("global", None)] if all_kids else [(k, k) for k in kid_ids]
        for lock_key, target_kid_id in targets:
            lock = self._memory_locks.setdefault(lock_key, asyncio.Lock())
            async with lock:
                try:
                    await self._update_one_memory(st, summarizer, target_kid_id, feedback)
                except Exception as e:
                    log.warning("LLM memory update failed (%s): %s", lock_key, type(e).__name__)

    async def _update_one_memory(
        self,
        st: AppState,
        summarizer: Any,
        target_kid_id: str | None,
        event: dict[str, Any],
    ) -> None:
        def read_current() -> tuple[str, str] | None:
            with session_scope(st.sessions) as db:
                if target_kid_id is None:
                    return (get_settings(db).learned_summary or ""), "global"
                kid = db.get(Kid, target_kid_id)
                return ((kid.learned_summary or ""), kid.name) if kid is not None else None

        loaded = await run_in_threadpool(read_current)
        if loaded is None:
            return
        current, kid_name = loaded
        cleaned = preferences_for_review(current)
        payload = {"current_summary": cleaned, "event": event}
        with_usage: Any = getattr(self.client, "summarize_memory_with_usage", None)
        t0 = time.monotonic()
        try:
            if callable(with_usage):
                call: Any = with_usage
                updated, usage = await call(payload)
            else:
                updated = await summarizer(payload)
                usage = LlmUsage()
        except (LlmError, json.JSONDecodeError):
            st.metrics.record_llm_request(kid_name, "summarize_memory", "parse_error", time.monotonic() - t0)
            raise
        except Exception:
            st.metrics.record_llm_request(kid_name, "summarize_memory", "error", time.monotonic() - t0)
            raise
        st.metrics.record_llm_request(kid_name, "summarize_memory", "ok", time.monotonic() - t0)
        model = (self.client.model if self.client is not None else "") or "unknown"
        st.metrics.record_llm_tokens(kid_name, "summarize_memory", model, usage)
        if not isinstance(updated, str):
            return
        updated = updated.strip()
        if updated == current or (cleaned and not updated):
            return

        def write_summary() -> None:
            with session_scope(st.sessions) as db:
                # Keep any edits a parent made while the model was running.
                table = Settings if target_kid_id is None else Kid
                db.execute(
                    update(table)
                    .where(table.id == (target_kid_id or 1), table.learned_summary == current)
                    .values(learned_summary=updated)
                )

        await run_in_threadpool(write_summary)
