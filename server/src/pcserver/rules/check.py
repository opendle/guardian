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
from ..models import AccessRequest, ChallengeResponse, Check, Device, Kid, new_id
from ..push.notify import PushPayload, access_request_payload, llm_notice_payload, send
from ..push.usage import record_usage_notification
from ..subjects import SubjectInfo, upsert_subject
from .engine import Evaluation, FocusSpec, evaluate
from .service import UsageCalculator, active_grants, get_settings, load_rules

if TYPE_CHECKING:
    from ..state import AppState

PENDING_TTL = 60
# LLM answers for apps depend on the window title: re-check soon, so a new title gets its own answer.
APP_TITLE_TTL = 120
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


def _same_challenge(previous: Check, current: CheckResult) -> bool:
    def identity(trace: dict[str, Any]) -> tuple[Any, ...]:
        rules = sorted(
            (a["kind"], a["rule_id"]) for a in trace.get("actions", []) if a["action"] == "challenge"
        )
        return trace.get("title_key"), rules

    if previous.source != current.source or identity(previous.trace) != identity(current.trace):
        return False
    return current.source == "rule" or previous.reason == current.reason


async def run_check(
    st: AppState, kid_id: str, device_id: str | None, subject: SubjectInfo, log: bool = True
) -> CheckResult:
    t0 = time.monotonic()

    def evaluate_sync() -> Evaluation:
        now = st.clock.now()
        with session_scope(st.sessions) as db:
            rules = _rules(st, db)
            kid = db.get(Kid, kid_id)
            device = db.get(Device, device_id) if device_id else None
            focus = (
                FocusSpec(
                    frozenset(kid.focus_group_ids), kid.focus_until, frozenset(kid.focus_suspended_grants)
                )
                if kid and kid.focus_until
                else None
            )
            return evaluate(
                rules,
                kid_id,
                subject,
                now,
                UsageCalculator(db, kid_id),
                active_grants(db, kid_id, now),
                focus,
                device.unlocked_until if device else None,
            )

    ev = await run_in_threadpool(evaluate_sync)
    trace = ev.trace()
    parent_note: str | None = None
    pending = False
    llm_review: str | None = None
    bounds: list[tuple[str, float]] = []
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
        # A parent can unlock a device or change a rule while a review runs.
        if llm is None or not llm.cache_hit:
            ev = await run_in_threadpool(evaluate_sync)
            trace = {**trace, **ev.trace()}
        if not ev.needs_llm:
            trace = ev.trace()
            out = ev.outcome()
            decision, source, reason, ttl = out.decision, out.source, out.reason, out.ttl_seconds
        elif llm is None:
            if "llm" not in trace:
                trace["llm"] = {"status": "pending"}
                pending = True
                # Keep access transparent while the LLM finishes; invalidate_cache triggers a re-check.
                out = ev.outcome(("allow", None), [("pending", PENDING_TTL)])
                decision, source, reason, ttl = (
                    out.decision,
                    "default" if out.decision == "allow" else out.source,
                    out.reason,
                    out.ttl_seconds,
                )
            else:
                decision, source, reason, ttl = (
                    "challenge",
                    "default",
                    "Guardian could not check this content.",
                    min(ev.ttl(), PENDING_TTL),
                )
        else:
            now = st.clock.now()
            bounds = [("llm_cache", (llm.expires_at - now).total_seconds())]
            if subject.kind == "app" and subject.window_title:
                bounds.append(("window_title", float(APP_TITLE_TTL)))
            enforced = _enforce_decision(llm.decision)
            out = ev.outcome((enforced, llm.kid_reason), bounds)
            decision, source, reason, ttl = out.decision, out.source, out.reason, out.ttl_seconds
            if source == "llm":
                parent_note = llm.parent_note.strip() or None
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

    if decision == "allow":
        reason = None
    elif not reason or not reason.strip():
        reason = (
            "Your parent requires permission for this content."
            if decision == "block"
            else "Your parent asks you to pause before you open this content."
        )
    if decision == "challenge":
        from ..llm.service import title_key

        trace["title_key"] = title_key(subject)
        trace["continue_seconds"] = ev.ttl([bound for bound in bounds if bound[0] == "llm_cache"])
    result = CheckResult(None, subject.key, decision, source, reason, ttl, pending, parent_note, trace)
    if not log:
        return result

    def store() -> tuple[str, str | None, str | None, list[PushPayload], str, bool]:
        nonlocal decision, reason, ttl
        now = st.clock.now()
        pushes: list[PushPayload] = []
        req_id: str | None = None
        req_exp: str | None = None
        created_request = False
        with session_scope(st.sessions) as db:
            srow = upsert_subject(db, subject, now)
            if decision == "challenge" and device_id:
                previous = db.scalar(
                    select(Check)
                    .join(ChallengeResponse, ChallengeResponse.check_id == Check.id)
                    .where(
                        ChallengeResponse.kid_id == kid_id,
                        ChallengeResponse.device_id == device_id,
                        ChallengeResponse.subject_id == srow.id,
                        ChallengeResponse.choice == "continue",
                        ChallengeResponse.at > now - timedelta(days=1),
                        Check.subject_id == srow.id,
                        Check.device_id == device_id,
                        Check.kid_id == kid_id,
                        Check.decision == "challenge",
                        Check.created_at > now - timedelta(days=1),
                        Check.trace["title_key"].as_string() == trace["title_key"],
                    )
                    .order_by(ChallengeResponse.at.desc())
                    .limit(1)
                )
                if previous and _same_challenge(previous, result):
                    seconds = min(
                        previous.trace.get("continue_seconds", previous.ttl_seconds),
                        get_settings(db).cache_minutes * 60,
                    )
                    remaining = int((previous.created_at + timedelta(seconds=seconds) - now).total_seconds())
                    if remaining >= 5:
                        trace["continued_check_id"] = previous.id
                        result.decision = decision = "allow"
                        result.reason = reason = None
                        result.ttl_seconds = ttl = min(ttl, remaining)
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
            kid_name = kid.name if kid is not None else "unknown"
            if source == "llm" and llm_review == "allow_notify" and kid is not None:
                if parent_note and record_usage_notification(db, kid_id, subject, "llm_notice", now):
                    pushes.append(llm_notice_payload(kid, srow, parent_note))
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
                    if (
                        recently_denied is None
                        and parent_note
                        and record_usage_notification(db, kid_id, subject, "llm_request", now)
                    ):
                        req = AccessRequest(
                            id=new_id(),
                            kid_id=kid_id,
                            device_id=device_id,
                            subject_id=srow.id,
                            check_id=c.id,
                            message=None,
                            status="pending",
                            created_at=now,
                            expires_at=now + BLOCK_ASK_TTL,
                        )
                        db.add(req)
                        db.flush()
                        req_id = req.id
                        req_exp = fmt_ts(req.expires_at)
                        created_request = True
                        pushes.append(
                            access_request_payload(req, kid, db.get(Device, device_id), parent_note)
                        )
            if decision != "allow" or (source == "llm" and "continued_check_id" not in trace):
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
            return c.id, req_id, req_exp, pushes, kid_name, created_request

    check_id, req_id, req_exp, pushes, kid_name, created_request = await run_in_threadpool(store)
    result.check_id = check_id
    result.request_id = req_id
    result.request_expires_at = req_exp
    st.metrics.record_check(
        kid_name, result.decision, result.source, subject.kind, time.monotonic() - t0, result.llm_pending
    )
    if created_request:
        st.metrics.record_access_request(kid_name, "requested")
    for p in pushes:
        if p.request_id is not None:
            st.hub.publish(
                "parents", "request", {"request_id": p.request_id, "kid_id": kid_id, "status": "pending"}
            )
        send(st, p)
    return result
