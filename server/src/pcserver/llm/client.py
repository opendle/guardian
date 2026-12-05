"""OpenAI-compatible Chat Completions client with structured output."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

from openai import AsyncOpenAI, BadRequestError

from .prompt import OUTPUT_SCHEMA, SYSTEM_PROMPT, user_message

log = logging.getLogger(__name__)


@dataclass
class LlmDecision:
    decision: str
    kid_reason: str
    parent_note: str
    model: str
    latency_ms: int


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
        text = await self._complete(messages, extra)
        data = parse_decision(text)
        return LlmDecision(
            decision=data["decision"],
            kid_reason=str(data.get("kid_reason") or "")[:160],
            parent_note=str(data.get("parent_note") or "")[:300],
            model=self.model,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )

    async def _complete(self, messages: list[Any], extra: dict[str, Any]) -> str:
        if self._structured:
            try:
                r = await self._client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    response_format={
                        "type": "json_schema",
                        "json_schema": {"name": "decision", "strict": True, "schema": OUTPUT_SCHEMA},
                    },
                    **extra,
                )
                return r.choices[0].message.content or ""
            except BadRequestError as e:
                if "response_format" not in str(e) and "json_schema" not in str(e):
                    raise
                log.warning("LLM endpoint rejects json_schema; using plain JSON")
                self._structured = False
        r = await self._client.chat.completions.create(model=self.model, messages=messages, **extra)
        return r.choices[0].message.content or ""
