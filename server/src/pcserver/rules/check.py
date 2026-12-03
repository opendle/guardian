"""One `/check`: rules engine + LLM step + decision log."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from starlette.concurrency import run_in_threadpool

from ..clock import fmt_ts
from ..db import session_scope
from ..models import Check
from ..subjects import SubjectInfo, upsert_subject
from .engine import Evaluation, evaluate
from .service import UsageCalculator, active_grants, load_rules

if TYPE_CHECKING:
    from ..state import AppState

PENDING_TTL = 60
# LLM answers for apps depend on the window title: re-check soon, so a new title gets its own answer.
APP_TITLE_TTL = 120


@dataclass
class CheckResult:
    check_id: str | None
    subject_key: str
    decision: str
    source: str
    reason: str | None
    ttl_seconds: int
    llm_pending: bool
    parent_note: str | None
    trace: dict[str, Any]


def _rules(st: AppState, db: Any) -> Any:
    rules = st.cached_rules()
    if rules is None:
        version = st.rules_version
        rules = load_rules(db)
        st.store_rules(version, rules)
    return rules


async def run_check(
    st: AppState, kid_id: str, device_id: str | None, subject: SubjectInfo, log: bool = True
) -> CheckResult:
    t0 = time.monotonic()

    def evaluate_sync() -> Evaluation:
        now = st.clock.now()
        with session_scope(st.sessions) as db:
            rules = _rules(st, db)
            return evaluate(
                rules, kid_id, subject, now, UsageCalculator(db, kid_id), active_grants(db, kid_id, now)
            )

    ev = await run_in_threadpool(evaluate_sync)
    trace = ev.trace()
    parent_note: str | None = None
    pending = False
    if ev.needs_llm:
        from ..llm.service import LlmUnavailable

        try:
            llm = await st.llm.decide(st, kid_id, subject, [g.name for g in ev.groups])
        except LlmUnavailable:
            llm = None
            trace["llm"] = {"status": "not_configured"}
        if llm is None:
            if "llm" not in trace:
                trace["llm"] = {"status": "pending"}
                pending = True
            decision, source, reason, ttl = "challenge", "default", None, PENDING_TTL
        else:
            now = st.clock.now()
            bounds = [("llm_cache", (llm.expires_at - now).total_seconds())]
            if subject.kind == "app" and subject.window_title:
                bounds.append(("window_title", float(APP_TITLE_TTL)))
            out = ev.outcome((llm.decision, llm.kid_reason), bounds)
            decision, source, reason, ttl = out.decision, out.source, out.reason, out.ttl_seconds
            parent_note = llm.parent_note or None
            trace["llm"] = {
                "status": "cache_hit" if llm.cache_hit else "answered",
                "decision": llm.decision,
                "kid_reason": llm.kid_reason,
                "model": llm.model,
                "latency_ms": llm.latency_ms,
            }
    else:
        out = ev.outcome()
        decision, source, reason, ttl = out.decision, out.source, out.reason, out.ttl_seconds

    result = CheckResult(None, subject.key, decision, source, reason, ttl, pending, parent_note, trace)
    if not log:
        return result

    def store() -> str:
        now = st.clock.now()
        with session_scope(st.sessions) as db:
            srow = upsert_subject(db, subject, now)
            c = Check(
                device_id=device_id,
                kid_id=kid_id,
                subject_id=srow.id,
                decision=decision,
                source=source,
                reason=reason,
                parent_note=parent_note,
                ttl_seconds=ttl,
                trace=trace,
                llm_pending=pending,
                latency_ms=int((time.monotonic() - t0) * 1000),
                created_at=now,
            )
            db.add(c)
            db.flush()
            if decision != "allow" or source == "llm":
                st.hub.publish(
                    "parents",
                    "decision",
                    {
                        "check_id": c.id,
                        "kid_id": kid_id,
                        "device_id": device_id,
                        "subject_key": subject.key,
                        "label": subject.display_name,
                        "decision": decision,
                        "source": source,
                        "reason": reason,
                        "parent_note": parent_note,
                        "at": fmt_ts(now),
                    },
                )
            return c.id

    result.check_id = await run_in_threadpool(store)
    return result
