"""Pure rules engine (architecture > Rules engine > Evaluation). No DB, no clock calls."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from ..subjects import SubjectInfo
from . import timeutil
from .matching import matches

RANK = {"allow": 0, "challenge": 1, "block": 2}
MAX_TTL = 86400
MIN_TTL = 5
PERIOD_WORD = {"day": "today", "week": "this week", "month": "this month"}
PERIOD_ADJ = {"day": "Daily", "week": "Weekly", "month": "Monthly"}
# Core macOS shell apps and Guardian itself must stay reachable and never trigger AI alerts.
EXEMPT_APPS = frozenset(
    {
        "com.apple.finder",
        "io.github.tubededentifrice.parentalcontrol",
        "io.github.tubededentifrice.parentalcontrol.dev",
    }
)
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True)
class MatcherSpec:
    kind: str
    value: str


@dataclass(frozen=True)
class ScheduleSpec:
    id: str
    weekdays: int
    start: str
    end: str
    action: str


@dataclass(frozen=True)
class LimitSpec:
    id: str
    period: str
    challenge_after_minutes: int | None
    block_after_minutes: int | None


@dataclass(frozen=True)
class PolicySpec:
    id: str
    all_kids: bool = True
    kid_ids: frozenset[str] = frozenset()
    enabled: bool = True
    schedule: tuple[ScheduleSpec, ...] = ()
    limits: tuple[LimitSpec, ...] = ()

    def applies_to(self, kid_id: str) -> bool:
        return self.enabled and (self.all_kids or kid_id in self.kid_ids)


@dataclass(frozen=True)
class GroupSpec:
    id: str
    name: str
    matchers: tuple[MatcherSpec, ...] = ()
    policies: tuple[PolicySpec, ...] = ()
    seed_key: str | None = None

    @property
    def is_global(self) -> bool:
        return any(m.kind == "all" for m in self.matchers)

    def matches(self, s: SubjectInfo) -> bool:
        return any(matches(m.kind, m.value, s) for m in self.matchers)

    def matches_app_explicitly(self, s: SubjectInfo) -> bool:
        return s.kind == "app" and any(m.kind == "app" and matches("app", m.value, s) for m in self.matchers)

    def matches_without_browser_fallback(self, s: SubjectInfo) -> bool:
        return any(m.kind != "browser" and matches(m.kind, m.value, s) for m in self.matchers)


@dataclass(frozen=True)
class GrantSpec:
    id: str
    scope_kind: str
    scope_value: str
    label: str
    starts_at: datetime
    ends_at: datetime


@dataclass(frozen=True)
class FocusSpec:
    group_ids: frozenset[str]
    ends_at: datetime
    suspended_grants: frozenset[str]


@dataclass(frozen=True)
class RuleSet:
    groups: tuple[GroupSpec, ...]
    default_app_action: str = "allow"
    default_web_action: str = "allow"
    timezone: str = "UTC"
    exempt_origins: frozenset[str] = frozenset()
    exempt_hosts: frozenset[str] = frozenset()
    cache_seconds: int = 3600

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def matching_groups(self, s: SubjectInfo, *, include_global: bool = False) -> list[GroupSpec]:
        explicit_app = s.kind == "app" and any(
            g.matches_app_explicitly(s)
            for g in self.groups
            if not g.is_global and g.seed_key != "always_allow"
        )
        out: list[GroupSpec] = []
        for g in self.groups:
            if g.is_global:
                if include_global:
                    out.append(g)
                continue
            if not g.matches(s):
                continue
            # Catch-all `browser` matchers must not pull in apps explicitly categorized elsewhere (e.g. T3 Code, iTerm2).
            if explicit_app and not g.matches_without_browser_fallback(s):
                continue
            out.append(g)
        return out


# (group_id, period, period_start) → on-screen seconds
UsageFn = Callable[[GroupSpec, str, datetime, datetime], float]


@dataclass
class RuleAction:
    action: str
    kind: str  # schedule | limit | default
    group_id: str | None = None
    group_name: str | None = None
    policy_id: str | None = None
    rule_id: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "kind": self.kind,
            "group_id": self.group_id,
            "group_name": self.group_name,
            "policy_id": self.policy_id,
            "rule_id": self.rule_id,
            **({"detail": self.detail} if self.detail else {}),
        }


@dataclass
class Outcome:
    decision: str
    source: str
    reason: str | None
    ttl_seconds: int


@dataclass
class Evaluation:
    groups: list[GroupSpec]
    actions: list[RuleAction]
    grant: GrantSpec | None
    needs_llm: bool
    base_source: str  # rule | default | grant
    ttl_until: list[tuple[str, float]]  # (why, seconds)
    usage: dict[str, dict[str, float]] = field(default_factory=dict)

    def _restrictive(self) -> RuleAction | None:
        best: RuleAction | None = None
        for a in self.actions:
            if a.action == "llm":
                continue
            if (
                best is None
                or RANK[a.action] > RANK[best.action]
                or (RANK[a.action] == RANK[best.action] and a.kind == "limit" and best.kind != "limit")
            ):
                best = a
        return best

    @property
    def blocked_without_llm(self) -> bool:
        r = self._restrictive()
        return r is not None and r.action == "block"

    def ttl(self, extra: list[tuple[str, float]] | None = None) -> int:
        vals = [MAX_TTL] + [s for _, s in self.ttl_until] + [s for _, s in (extra or [])]
        return int(max(MIN_TTL, min(MAX_TTL, math.ceil(min(vals)))))

    def outcome(
        self, llm: tuple[str, str | None] | None = None, extra_ttl: list[tuple[str, float]] | None = None
    ) -> Outcome:
        """Final decision. `llm` = (decision, kid_reason) when the LLM step ran."""
        ttl = self.ttl(extra_ttl)
        if self.grant is not None:
            return Outcome("allow", "grant", None, ttl)
        r = self._restrictive()
        if self.needs_llm and llm is not None:
            llm_dec, llm_reason = llm
            if r is None or RANK[llm_dec] >= RANK[r.action]:
                return Outcome(llm_dec, "llm", llm_reason or None, ttl)
            return Outcome(r.action, self.base_source, r.reason, ttl)
        if r is None:  # only `llm` actions and no LLM answer: caller handles
            raise ValueError("LLM answer required")
        return Outcome(r.action, self.base_source, r.reason, ttl)

    def trace(self) -> dict[str, Any]:
        return {
            "groups": [{"id": g.id, "name": g.name} for g in self.groups],
            "grant": (
                {"id": self.grant.id, "scope_kind": self.grant.scope_kind, "label": self.grant.label}
                if self.grant
                else None
            ),
            "actions": [a.as_dict() for a in self.actions],
            "usage_minutes": {
                gid: {p: round(s / 60, 1) for p, s in per.items()} for gid, per in self.usage.items()
            },
            "ttl_limits": [{"why": w, "seconds": round(s)} for w, s in self.ttl_until if s < MAX_TTL],
        }


def grant_matches(g: GrantSpec, s: SubjectInfo, groups: list[GroupSpec]) -> bool:
    k, v = g.scope_kind, g.scope_value
    if k == "subject":
        return s.key == v
    if k == "app":
        return s.kind == "app" and (s.bundle_id or "").lower() == v.lower()
    if k == "domain":
        return matches("domain", v, s)
    if k == "youtube_channel":
        return s.channel_id == v
    if k == "group":
        return any(gr.id == v for gr in groups)
    return False


def fmt_minutes(m: float) -> str:
    m = int(m)
    if m < 120:
        return f"{m} minutes"
    h, r = divmod(m, 60)
    return f"{h} h {r:02d} min" if r else f"{h} hours"


def _schedule_reason(action: str, group: str, w: timeutil.ActiveWindow, tz: ZoneInfo) -> str | None:
    if action == "block":
        return (
            f"{group}: blocked."
            if w.all_day
            else f"{group}: blocked until {timeutil.local_hm(w.end_utc, tz)}."
        )
    if action == "challenge":
        return f"Your schedule asks you to pause before you use {group}."
    return None


def _subject_origin(url: str | None) -> str | None:
    if not url:
        return None
    p = urlsplit(url)
    if not p.scheme or not p.netloc:
        return None
    return f"{p.scheme}://{p.netloc}".lower()


def _is_exempt_web(rules: RuleSet, subject: SubjectInfo) -> bool:
    if subject.kind != "web":
        return False
    if rules.exempt_hosts and (subject.host or "").lower() in rules.exempt_hosts:
        return True
    if rules.exempt_origins:
        origin = _subject_origin(subject.url)
        if origin is not None and origin in rules.exempt_origins:
            return True
    return False


def evaluate(
    rules: RuleSet,
    kid_id: str,
    subject: SubjectInfo,
    now: datetime,
    usage: UsageFn,
    grants: list[GrantSpec] | tuple[GrantSpec, ...] = (),
    focus: FocusSpec | None = None,
    unlocked_until: datetime | None = None,
) -> Evaluation:
    tz = rules.tz
    groups = rules.matching_groups(subject)
    ttl_until = [("cache", float(rules.cache_seconds))]
    if (subject.kind == "app" and (subject.bundle_id or "").lower() in EXEMPT_APPS) or _is_exempt_web(
        rules, subject
    ):
        return Evaluation(groups, [RuleAction("allow", "rule")], None, False, "rule", ttl_until)
    if unlocked_until and unlocked_until > now:
        ttl_until.append(("unlock_end", (unlocked_until - now).total_seconds()))
        return Evaluation(groups, [RuleAction("allow", "unlock")], None, False, "grant", ttl_until)

    eval_groups = rules.matching_groups(subject, include_global=True)
    restricted = (
        focus is not None and focus.ends_at > now and not any(g.id in focus.group_ids for g in groups)
    )
    for g in grants:
        if restricted and focus and g.id in focus.suspended_grants:
            continue
        if g.starts_at <= now < g.ends_at and grant_matches(g, subject, eval_groups):
            ttl_until.append(("grant_end", (g.ends_at - now).total_seconds()))
            return Evaluation(groups, [], g, False, "grant", ttl_until)
    if restricted and focus:
        ttl_until.append(("focus_end", (focus.ends_at - now).total_seconds()))
        names = [g.name for g in rules.groups if g.id in focus.group_ids]
        allowed = " and ".join(names) if 1 <= len(names) <= 2 else "the groups your parent selected"
        end = focus.ends_at.astimezone(tz)
        until = end.strftime("%H:%M" if end.date() == now.astimezone(tz).date() else "%d %b at %H:%M")
        action = RuleAction(
            "block",
            "focus",
            detail={"group_ids": sorted(focus.group_ids)},
            reason=f"Your parent limited access to {allowed} until {until}.",
        )
        return Evaluation(groups, [action], None, False, "rule", ttl_until)

    # 2–3. Actions from active schedules and usage limits of matching groups (including global "all" groups).
    actions: list[RuleAction] = []
    usage_seen: dict[str, dict[str, float]] = {}
    permanent_allow_ids: set[str] = set()
    skip_review = False
    for group in eval_groups:
        for p in group.policies:
            if not p.applies_to(kid_id):
                continue
            for e in p.schedule:
                nb = timeutil.next_boundary(e.weekdays, e.start, e.end, now, tz)
                if nb is not None:
                    bound = (f"schedule:{e.id}", (nb - now).total_seconds())
                    ttl_until.append(bound)
                w = timeutil.active_window(e.weekdays, e.start, e.end, now, tz)
                if w is None:
                    continue
                ra = RuleAction(
                    e.action,
                    "schedule",
                    group.id,
                    group.name,
                    p.id,
                    e.id,
                    {"start": e.start, "end": e.end, "weekdays": e.weekdays},
                    _schedule_reason(e.action, group.name, w, tz),
                )
                actions.append(ra)
                if e.action == "allow" and not group.is_global:
                    skip_review = True
                    if group.seed_key == "always_allow":
                        permanent_allow_ids.add(group.id)
            for lim in p.limits:
                pa, pb = timeutil.period_bounds(lim.period, now, tz)
                used = usage(group, lim.period, pa, now)
                usage_seen.setdefault(group.id, {})[lim.period] = used
                used_min = used / 60
                reached = False
                for thr, act in (
                    (lim.block_after_minutes, "block"),
                    (lim.challenge_after_minutes, "challenge"),
                ):
                    if thr is None:
                        continue
                    if used >= thr * 60:
                        reached = True
                        if act == "block":
                            reason = f"{PERIOD_ADJ[lim.period]} limit for {group.name} reached."
                        else:
                            reason = f"You used {group.name} for {fmt_minutes(used_min)} {PERIOD_WORD[lim.period]}."
                        actions.append(
                            RuleAction(
                                act,
                                "limit",
                                group.id,
                                group.name,
                                p.id,
                                lim.id,
                                {
                                    "period": lim.period,
                                    "used_minutes": round(used_min, 1),
                                    "after_minutes": thr,
                                },
                                reason,
                            )
                        )
                        break  # block wins over challenge for the same limit
                for thr in (lim.challenge_after_minutes, lim.block_after_minutes):
                    if thr is not None and used < thr * 60:
                        ttl_until.append((f"limit:{lim.id}", thr * 60 - used))
                if reached:
                    ttl_until.append((f"period_end:{lim.id}", (pb - now).total_seconds()))

    base_source = "rule"
    default = rules.default_app_action if subject.kind == "app" else rules.default_web_action
    if not actions or (
        default in ("challenge", "block")
        and all(a.action == "allow" and a.group_id in permanent_allow_ids for a in actions)
    ):
        base_source = "default"
        actions.append(RuleAction(default, "default"))

    has_llm = any(a.action == "llm" for a in actions)
    ev = Evaluation(groups, actions, None, False, base_source, ttl_until, usage_seen)
    ev.needs_llm = has_llm and not skip_review and not ev.blocked_without_llm
    return ev
