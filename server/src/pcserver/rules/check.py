"""One `/check`: rules engine + LLM step + decision log."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from ..clock import fmt_ts
from ..db import session_scope
from ..models import AccessRequest, Check, Device, Kid, new_id
from ..push.notify import PushPayload, access_request_payload, llm_notice_payload, send
from ..subjects import SubjectInfo, upsert_subject
from .engine import Evaluation, evaluate
from .service import UsageCalculator, active_grants, load_rules

if TYPE_CHECKING:
    from ..state import AppState

PENDING_TTL = 60
# LLM answers for apps depend on the window title: re-check soon, so a new title gets its own answer.
APP_TITLE_TTL = 120
LLM_NOTICE_DEBOUNCE = timedelta(minutes=15)
BLOCK_ASK_TTL = timedelta(minutes=30)
BLOCK_ASK_DENY_COOLDOWN = timedelta(minutes=30)


def _enforce_decision(review: str) -> str:
    if review == "allow_notify":
        return "allow"
    if review == "block_ask":
        return "block"
    return review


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
    request_id: str | None = None
    request_expires_at: str | None = None


def _rules(st: AppState, db: Any) -> Any:
    rules = st.cached_rules()
    if rules is None:
        version = st.rules_version
        rules = load_rules(db, public_url=st.config.public_url)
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
    llm_review: str | None = None
    if ev.needs_llm:
        from ..llm.service import LlmFailed, LlmUnavailable

        try:
            llm = await st.llm.decide(st, kid_id, subject, [g.name for g in ev.groups])
        except LlmUnavailable:
            llm = None
            trace["llm"] = {"status": "not_configured"}
        except LlmFailed:
            llm = None
            trace["llm"] = {"status": "failed"}
        if llm is None:
            if "llm" not in trace:
                trace["llm"] = {"status": "pending"}
                pending = True
                # Keep access transparent while the LLM finishes; invalidate_cache triggers a re-check.
                decision, source, reason, ttl = "allow", "default", None, PENDING_TTL
            else:
                decision, source, reason, ttl = "challenge", "default", None, PENDING_TTL
        else:
            now = st.clock.now()
            bounds = [("llm_cache", (llm.expires_at - now).total_seconds())]
            if subject.kind == "app" and subject.window_title:
                bounds.append(("window_title", float(APP_TITLE_TTL)))
            enforced = _enforce_decision(llm.decision)
            out = ev.outcome((enforced, llm.kid_reason), bounds)
            decision, source, reason, ttl = out.decision, out.source, out.reason, out.ttl_seconds
            parent_note = llm.parent_note or None
            llm_review = llm.decision
            trace["llm"] = {
                "status": "cache_hit" if llm.cache_hit else "answered",
                "decision": enforced,
                "review": llm.decision,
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

    def store() -> tuple[str, str | None, str | None, list[PushPayload]]:
        now = st.clock.now()
        pushes: list[PushPayload] = []
        req_id: str | None = None
        req_exp: str | None = None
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
            kid = db.get(Kid, kid_id)
            if source == "llm" and llm_review == "allow_notify" and kid is not None:
                recent = db.scalars(
                    select(Check).where(
                        Check.kid_id == kid_id,
                        Check.subject_id == srow.id,
                        Check.source == "llm",
                        Check.created_at > now - LLM_NOTICE_DEBOUNCE,
                        Check.id != c.id,
                    )
                ).all()
                already = any((r.trace or {}).get("llm", {}).get("review") == "allow_notify" for r in recent)
                if not already:
                    pushes.append(llm_notice_payload(kid, srow, parent_note, reason))
            elif source == "llm" and llm_review == "block_ask" and device_id is not None and kid is not None:
                existing = db.scalar(
                    select(AccessRequest)
                    .where(
                        AccessRequest.kid_id == kid_id,
                        AccessRequest.subject_id == srow.id,
                        AccessRequest.status == "pending",
                        AccessRequest.expires_at > now,
                    )
                    .order_by(AccessRequest.created_at.desc())
                    .limit(1)
                )
                if existing is not None:
                    req_id = existing.id
                    req_exp = fmt_ts(existing.expires_at)
                else:
                    recently_denied = db.scalar(
                        select(AccessRequest.id)
                        .where(
                            AccessRequest.kid_id == kid_id,
                            AccessRequest.subject_id == srow.id,
                            AccessRequest.status == "denied",
                            AccessRequest.resolved_at.is_not(None),
                            AccessRequest.resolved_at > now - BLOCK_ASK_DENY_COOLDOWN,
                        )
                        .limit(1)
                    )
                    if recently_denied is None:
                        req = AccessRequest(
                            id=new_id(),
                            kid_id=kid_id,
                            device_id=device_id,
                            subject_id=srow.id,
                            check_id=c.id,
                            message=(parent_note or reason or "AI review asked for approval.")[:300],
                            status="pending",
                            created_at=now,
                            expires_at=now + BLOCK_ASK_TTL,
                        )
                        db.add(req)
                        db.flush()
                        req_id = req.id
                        req_exp = fmt_ts(req.expires_at)
                        st.hub.publish(
                            "parents",
                            "request",
                            {"request_id": req.id, "kid_id": kid_id, "status": "pending"},
                        )
                        pushes.append(access_request_payload(req, kid, db.get(Device, device_id)))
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
            return c.id, req_id, req_exp, pushes

    check_id, req_id, req_exp, pushes = await run_in_threadpool(store)
    result.check_id = check_id
    result.request_id = req_id
    result.request_expires_at = req_exp
    for p in pushes:
        send(st, p)
    return result
