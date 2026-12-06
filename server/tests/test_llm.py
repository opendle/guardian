"""LLM client (mock HTTP), prompt input, shared in-flight calls."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from pcserver.clock import fmt_ts
from pcserver.db import session_scope
from pcserver.llm.client import LlmClient, LlmError, parse_decision
from pcserver.llm.context import age_on, build_payload
from pcserver.models import Kid
from pcserver.state import AppState
from pcserver.subjects import SubjectIn, to_info

from .conftest import FakeLlm, add_kid, bearer, pair_device, set_policy


def completion(content: str) -> dict[str, Any]:
    return {
        "id": "c1",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}
        ],
    }


def test_client_structured_output() -> None:
    seen: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        out = {"decision": "challenge", "kid_reason": "x" * 400, "parent_note": "Stunt video."}
        return httpx.Response(200, json=completion(json.dumps(out)))

    c = LlmClient(
        "http://llm.test/v1",
        "k",
        "m",
        "low",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    d = asyncio.run(c.decide({"kid": {"name": "A"}}))
    assert (d.decision, len(d.kid_reason), d.parent_note, d.model) == ("challenge", 160, "Stunt video.", "m")
    body = seen[0]
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["reasoning_effort"] == "low"
    assert body["messages"][0]["role"] == "system" and "Mark Rober" in body["messages"][0]["content"]
    assert json.loads(body["messages"][1]["content"]) == {"kid": {"name": "A"}}


def test_client_falls_back_to_plain_json() -> None:
    calls: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        calls.append(body)
        if "response_format" in body:
            return httpx.Response(
                400, json={"error": {"message": "response_format json_schema is not supported"}}
            )
        return httpx.Response(
            200, json=completion('Sure: {"decision": "allow", "kid_reason": "Ok", "parent_note": "n"}')
        )

    c = LlmClient(
        "http://llm.test/v1", "k", "m", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    assert asyncio.run(c.decide({})).decision == "allow"
    assert asyncio.run(c.decide({})).decision == "allow"
    assert ["response_format" in b for b in calls] == [True, False, False]


@pytest.mark.parametrize("text", ["", "no json", '{"decision": "maybe"}'])
def test_parse_errors(text: str) -> None:
    with pytest.raises(LlmError):
        parse_decision(text)


@pytest.mark.parametrize("decision", ["allow", "allow_notify", "challenge", "block_ask", "block"])
def test_parse_five_decisions(decision: str) -> None:
    parsed = parse_decision(json.dumps({"decision": decision, "kid_reason": "ok", "parent_note": "note"}))
    assert parsed["decision"] == decision


def test_age() -> None:
    from datetime import date

    assert age_on(date(2014, 5, 12), date(2026, 5, 11)) == 11
    assert age_on(date(2014, 5, 12), date(2026, 5, 12)) == 12
    assert age_on(None, date(2026, 1, 1)) is None


def test_payload_today_summary(parent: TestClient, st: AppState) -> None:
    kid = add_kid(parent)
    _d, tok = pair_device(parent, kid["id"])
    now = st.clock.now()

    def seg(i: int, subject: dict[str, Any], start_min: int, minutes: int) -> dict[str, Any]:
        a = now - timedelta(minutes=start_min)
        return {
            "id": f"s{i}",
            "subject": subject,
            "started_at": fmt_ts(a),
            "ended_at": fmt_ts(a + timedelta(minutes=minutes)),
            "open": False,
        }

    beast = {
        "kind": "web",
        "url": "https://www.youtube.com/watch?v=b1",
        "title": "Last To Leave - YouTube",
        "meta": {"site": "youtube", "video_id": "b1", "channel_name": "MrBeast"},
    }
    short = {
        "kind": "web",
        "url": "https://www.youtube.com/shorts/s1",
        "title": "lol",
        "meta": {"site": "youtube", "page": "shorts", "video_id": "s1", "is_short": True},
    }
    mc = {"kind": "app", "bundle_id": "com.mojang.minecraftlauncher", "app_name": "Minecraft"}
    segs = [seg(1, beast, 120, 25), seg(2, short, 90, 12), seg(3, mc, 70, 40)]
    parent.post("/api/device/v1/usage", json={"segments": segs}, headers=bearer(tok))
    parent.patch("/api/settings", json={"global_instructions": "No horror."})
    with session_scope(st.sessions) as db:
        k = db.get(Kid, kid["id"])
        assert k is not None
        subj = to_info(
            SubjectIn(
                kind="web", url="https://www.youtube.com/watch?v=x", title="New", meta={"site": "youtube"}
            )
        )
        from zoneinfo import ZoneInfo

        p = build_payload(db, k, subj, ["YouTube"], "No horror.", now, ZoneInfo("Europe/Paris"))
    assert p["kid"] == {"name": "Alice", "age": 12, "instructions": "Likes science."}
    assert p["now"] == {"local_time": "19:04", "weekday": "Thursday"}
    t = p["today"]
    assert t["total_minutes"] == 77
    assert t["top"][0] == {"name": "Minecraft", "minutes": 40.0}
    assert {"name": "www.youtube.com", "minutes": 37.0} in t["top"]
    assert t["youtube_videos"][0] == {"title": "Last To Leave", "channel_name": "MrBeast", "minutes": 25.0}
    assert t["youtube_shorts_minutes"] == 12.0
    assert t["minutes_on_this_site_or_app"] == 37.0
    assert p["global_instructions"] == "No horror."


def test_concurrent_checks_share_one_call(st: AppState, parent: TestClient, llm: FakeLlm) -> None:
    kid = add_kid(parent)
    llm.delay = 0.3
    subj = to_info(SubjectIn(kind="web", url="https://www.youtube.com/watch?v=c", title="t"))

    async def both() -> list[Any]:
        return await asyncio.gather(*(st.llm.decide(st, kid["id"], subj, ["YouTube"]) for _ in range(3)))

    res = asyncio.run(both())
    assert len(llm.calls) == 1
    assert all(r is not None and r.decision == "allow" for r in res)


def test_app_answers_per_window_title(parent: TestClient, llm: FakeLlm) -> None:
    set_policy(
        parent, "AI chat", schedule=[{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "llm"}]
    )
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])

    def check(title: str) -> dict[str, Any]:
        subj = {"kind": "app", "bundle_id": "com.openai.chat", "app_name": "ChatGPT", "window_title": title}
        return parent.post("/api/device/v1/check", json={"subject": subj}, headers=bearer(tok)).json()

    first = check("Volcano facts")
    assert first["ttl_seconds"] == 120
    check("volcano  facts")
    assert len(llm.calls) == 1
    llm.answer = ("block", "Do your essay yourself.", "Homework by AI.")
    assert check("Write my essay")["decision"] == "block"
    assert len(llm.calls) == 2
    assert llm.calls[-1]["subject"]["window_title"] == "Write my essay"


def test_app_titles_capped_per_day(parent: TestClient, llm: FakeLlm, monkeypatch: pytest.MonkeyPatch) -> None:
    from pcserver.llm import service

    monkeypatch.setattr(service, "MAX_TITLES_PER_APP", 2)
    set_policy(
        parent, "AI chat", schedule=[{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "llm"}]
    )
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    for i in range(5):
        subj = {
            "kind": "app",
            "bundle_id": "com.openai.chat",
            "app_name": "ChatGPT",
            "window_title": f"T{'x' * i}",
        }
        parent.post("/api/device/v1/check", json={"subject": subj}, headers=bearer(tok))
    assert len(llm.calls) == 3  # 2 titles, then one answer for the app


def test_kid_profile_edit_clears_device_caches(
    parent: TestClient, published: list[tuple[str, str, dict[str, Any]]]
) -> None:
    kid = add_kid(parent)
    did, _tok = pair_device(parent, kid["id"])
    parent.patch(f"/api/kids/{kid['id']}", json={"name": "Ally"})
    assert ("device:" + did, "invalidate_cache", {"all": True}) not in published
    parent.patch(f"/api/kids/{kid['id']}", json={"instructions": "No games."})
    assert published[-1] == ("device:" + did, "invalidate_cache", {"all": True})
    published.clear()
    parent.patch(f"/api/kids/{kid['id']}", json={"birthdate": "2012-01-01"})
    assert published[-1] == ("device:" + did, "invalidate_cache", {"all": True})
    published.clear()
    parent.patch(f"/api/kids/{kid['id']}", json={"learned_summary": "- Approved science channels."})
    assert published[-1] == ("device:" + did, "invalidate_cache", {"all": True})


def test_client_summarize_memory() -> None:
    seen: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return httpx.Response(200, json=completion(json.dumps({"summary": "- Allow science videos."})))

    c = LlmClient(
        "http://llm.test/v1",
        "k",
        "m",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    out = asyncio.run(
        c.summarize_memory(
            {"current_summary": "", "event": {"outcome": "approved", "subject": {"label": "Science"}}}
        )
    )
    assert out == "- Allow science videos."
    assert seen[0]["response_format"]["json_schema"]["name"] == "memory_summary"
