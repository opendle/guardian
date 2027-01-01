"""OpenAI-compatible Chat Completions client with structured output."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from openai import AsyncOpenAI, BadRequestError

from .prompt import (
    CONCERNS,
    MEMORY_OUTPUT_SCHEMA,
    MEMORY_SYSTEM_PROMPT,
    OUTPUT_SCHEMA,
    SYSTEM_PROMPT,
    user_message,
)

log = logging.getLogger(__name__)


def _clean(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _vague(text: str) -> bool:
    return len(text.split()) < 2 or text.casefold().rstrip(".!") in {
        "ask a parent",
        "ask your parents",
        "access is blocked",
        "blocked by ai",
        "this is blocked",
        "take a break",
        "please think again",
        "please try later",
        "not now",
        "try later",
        "not allowed",
        "access denied",
        "think again",
    }


@dataclass(frozen=True)
class LlmUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0


def _extract_usage(response: Any) -> LlmUsage:
    u = getattr(response, "usage", None)
    if u is None:
        return LlmUsage()
    return LlmUsage(
        input_tokens=int(getattr(u, "prompt_tokens", 0) or 0),
        output_tokens=int(getattr(u, "completion_tokens", 0) or 0),
        cached_input_tokens=int(getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", 0) or 0),
        reasoning_tokens=int(
            getattr(getattr(u, "completion_tokens_details", None), "reasoning_tokens", 0) or 0
        ),
    )


@dataclass
class LlmDecision:
    decision: str
    kid_reason: str
    parent_note: str
    model: str
    latency_ms: int
    concern: str = "none"
    usage: LlmUsage = field(default_factory=LlmUsage)

    def __post_init__(self) -> None:
        self.parent_note = _clean(self.parent_note)[:300]
        if self.decision in ("allow", "allow_notify"):
            self.kid_reason = ""
            return
        reason = _clean(self.kid_reason)
        if _vague(reason) or len(reason.split()) < 3 or "?" in reason or len(reason) > 160:
            # A parent note can contain private information. Never show it to the child.
            reason = CONCERNS.get(
                self.concern, "Guardian could not confirm that this activity fits your family's rules."
            )
        self.kid_reason = reason
        if _vague(self.parent_note):
            self.parent_note = reason


class LlmError(Exception):
    pass


LLM_DECISIONS = ("allow", "allow_notify", "challenge", "block_ask", "block")


def parse_decision(text: str) -> dict[str, Any]:
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise LlmError("no JSON in LLM output")
    data = json.loads(m.group(0))
    if data.get("decision") not in LLM_DECISIONS:
        raise LlmError(f"bad decision {data.get('decision')!r}")
    return data


def parse_memory(text: str, previous: list[str]) -> str:
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise LlmError("no JSON in memory LLM output")
    data = json.loads(m.group(0))
    preferences = data.get("preferences")
    remove = data.get("remove")
    if not isinstance(preferences, list) or not isinstance(remove, list):
        raise LlmError("missing preference changes in memory LLM output")
    if not all(type(i) is int and 0 <= i < len(previous) for i in remove):
        raise LlmError("invalid preference index")
    additions = [_clean(p).lstrip("-• ") for p in preferences]
    if any(not line or len(line) > 160 or SITE.search(line) for line in additions):
        raise LlmError("invalid preference")
    lines: dict[str, str] = {}
    remaining = [line for i, line in enumerate(previous) if i not in remove]
    for item in additions + remaining:
        line = _clean(item).lstrip("-• ")
        if not line:
            continue
        lines.setdefault(line.casefold().rstrip("."), f"- {line}")
        if len(lines) == 8:
            break
    return "\n".join(lines.values())


SITE = re.compile(r"https?://|\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b", re.I)


def preferences_for_review(summary: str) -> str:
    """Keep legacy lists of sites out of reviews until the next summary update."""
    return "\n".join(line for line in summary.splitlines() if not SITE.search(line)).strip()


class LlmClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        reasoning_effort: str | None = None,
        http_client: Any = None,
    ) -> None:
        self.model = model
        self.reasoning_effort = reasoning_effort
        self._client = AsyncOpenAI(
            base_url=base_url, api_key=api_key, timeout=60, max_retries=1, http_client=http_client
        )
        self._structured = True

    async def decide(self, payload: dict[str, Any]) -> LlmDecision:
        messages: list[Any] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message(payload)},
        ]
        extra: dict[str, Any] = {}
        if self.reasoning_effort:
            extra["reasoning_effort"] = self.reasoning_effort
        t0 = time.monotonic()
        text, usage = await self._complete(messages, extra, "decision", OUTPUT_SCHEMA)
        data = parse_decision(text)
        return LlmDecision(
            decision=data["decision"],
            kid_reason=data.get("kid_reason", ""),
            parent_note=data.get("parent_note", ""),
            concern=_clean(data.get("concern")),
            model=self.model,
            latency_ms=int((time.monotonic() - t0) * 1000),
            usage=usage,
        )

    async def summarize_memory_with_usage(self, payload: dict[str, Any]) -> tuple[str, LlmUsage]:
        previous = [
            line.strip().lstrip("-• ")
            for line in preferences_for_review(payload["current_summary"]).splitlines()
            if line.strip()
        ]
        messages: list[Any] = [
            {"role": "system", "content": MEMORY_SYSTEM_PROMPT},
            {"role": "user", "content": user_message({"existing": previous, "event": payload["event"]})},
        ]
        extra: dict[str, Any] = {}
        if self.reasoning_effort:
            extra["reasoning_effort"] = self.reasoning_effort
        text, usage = await self._complete(messages, extra, "memory_summary", MEMORY_OUTPUT_SCHEMA)
        return parse_memory(text, previous), usage

    async def summarize_memory(self, payload: dict[str, Any]) -> str:
        updated, _ = await self.summarize_memory_with_usage(payload)
        return updated

    async def _complete(
        self, messages: list[Any], extra: dict[str, Any], schema_name: str, schema: dict[str, Any]
    ) -> tuple[str, LlmUsage]:
        if self._structured:
            try:
                r = await self._client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    response_format={
                        "type": "json_schema",
                        "json_schema": {"name": schema_name, "strict": True, "schema": schema},
                    },
                    **extra,
                )
                return r.choices[0].message.content or "", _extract_usage(r)
            except BadRequestError as e:
                if "response_format" not in str(e) and "json_schema" not in str(e):
                    raise
                log.warning("LLM endpoint rejects json_schema; using plain JSON")
                self._structured = False
        r = await self._client.chat.completions.create(model=self.model, messages=messages, **extra)
        return r.choices[0].message.content or "", _extract_usage(r)
