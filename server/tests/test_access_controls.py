"""Access controls through the parent and device APIs."""

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pcserver.clock import FrozenClock, fmt_ts
from pcserver.db import session_scope
from pcserver.llm.client import LlmDecision
from pcserver.models import Device
from pcserver.state import AppState
from pcserver.tasks import tick

from .conftest import FakeLlm, Pushes, add_kid, bearer, group_id, pair_device, set_policy
from .test_device_flow import SAFARI, check, device, subscribe

EDU = {"kind": "web", "url": "https://www.khanacademy.org/lesson"}
GAME = {"kind": "web", "url": "https://poki.com/game"}
ALL_DAY = {"weekdays": 127, "start": "00:00", "end": "00:00"}


def test_group_block_and_full_unlock(parent: TestClient, clock: FrozenClock, published: list[Any]) -> None:
    a, b, c = [add_kid(parent, name)["id"] for name in ("Alice", "Bob", "Cal")]
    did, first = pair_device(parent, a)
    _, second = pair_device(parent, a, "Other")
    _, bob = pair_device(parent, b)
    _, cal = pair_device(parent, c)
    edu, games = [group_id(parent, name) for name in ("Education", "Games")]
    parent.post(
        f"/api/kids/{a}/grants", json={"minutes": 60, "scope": {"kind": "domain", "value": "poki.com"}}
    )
    end = fmt_ts(clock.now() + timedelta(minutes=25))
    payload = {"kid_ids": [a, b], "group_ids": [edu], "ends_at": end}
    assert parent.put("/api/focus", json={**payload, "kid_ids": [a, "missing"]}).status_code == 404
    assert (
        parent.put("/api/focus", json={**payload, "group_ids": [group_id(parent, "Everything")]}).status_code
        == 400
    )
    assert parent.put("/api/focus", json={**payload, "ends_at": fmt_ts(clock.now())}).status_code == 400
    assert parent.get(f"/api/kids/{a}").json()["focus"] is None
    r = parent.put("/api/focus", json=payload)
    assert r.status_code == 200 and len(r.json()) == 2
    assert (f"device:{did}", "invalidate_cache", {"all": True}) in published
    assert parent.delete(f"/api/groups/{edu}").status_code == 400
    assert parent.post(f"/api/groups/{edu}/matchers", json={"kind": "all", "value": "*"}).status_code == 400
    live = {k["kid"]["id"]: k["kid"]["focus"] for k in parent.get("/api/live/snapshot").json()["kids"]}
    assert live[a] == live[b] == {"group_ids": [edu], "ends_at": end}
    assert live[c] is None
    for tok in (first, second, bob):
        d = check(parent, tok, GAME)
        assert d["decision"] == "block" and "Education" in d["reason"] and d["ttl_seconds"] == 1500
        assert check(parent, tok, EDU)["decision"] == "allow"
        assert check(parent, tok, {"kind": "app", "bundle_id": "com.apple.finder"})["decision"] == "allow"
    assert check(parent, cal, GAME)["decision"] == "allow"

    d = check(parent, first, GAME)
    parent.post(
        "/api/device/v1/access-requests",
        headers=bearer(first),
        json={"id": "bypass", "check_id": d["check_id"], "subject": GAME},
    )
    request = parent.get("/api/requests/bypass").json()
    assert request["reason"] == d["reason"]
    assert parent.post("/api/requests/bypass/approve", json={"minutes": 5}).is_success
    assert check(parent, second, GAME)["source"] == "grant"
    clock.advance(minutes=5)
    assert check(parent, first, GAME)["decision"] == "block"
    assert parent.put("/api/focus", json={**payload, "kid_ids": [b], "group_ids": [games, edu]}).is_success
    assert check(parent, bob, GAME)["decision"] == "allow"
    assert parent.delete(f"/api/kids/{b}/focus").status_code == 204
    assert parent.get(f"/api/kids/{b}").json()["focus"] is None
    assert parent.put("/api/focus", json={**payload, "kid_ids": [b]}).is_success
    result = parent.post(f"/api/kids/{a}/unlock", json={"minutes": 15})
    assert result.status_code == 200 and len(result.json()) == 2
    assert parent.get(f"/api/kids/{a}").json()["focus"] is None
    for tok in (first, second):
        cfg = parent.get("/api/device/v1/config", headers=bearer(tok)).json()
        assert cfg["unlocked_until"] == fmt_ts(clock.now() + timedelta(minutes=15))
        assert check(parent, tok, SAFARI)["ttl_seconds"] == 900
        assert check(parent, tok, SAFARI)["decision"] == "allow"
    assert check(parent, bob, GAME)["decision"] == "block"
    clock.advance(minutes=15)
    assert check(parent, first, SAFARI)["decision"] == "block"
    clock.advance(minutes=5)
    assert check(parent, bob, GAME)["decision"] == "allow"
    assert parent.get(f"/api/kids/{b}").json()["focus"] is None


def test_ai_exception_preserves_restrictions(parent: TestClient, llm: FakeLlm) -> None:
    kid = add_kid(parent)["id"]
    _, tok = pair_device(parent, kid)
    set_policy(parent, "Education", schedule=[{**ALL_DAY, "action": "allow"}])
    set_policy(parent, "Everything", schedule=[{**ALL_DAY, "action": "llm"}])
    llm.answer = ("challenge", "This game can distract you from school.", "This is a game during study time.")
    assert check(parent, tok, EDU)["decision"] == "allow"
    assert not llm.calls
    d = check(parent, tok, GAME)
    assert d["decision"] == "challenge"
    parent.post(
        "/api/device/v1/access-requests",
        headers=bearer(tok),
        json={"id": "ask", "check_id": d["check_id"], "subject": GAME, "message": "One round?"},
    )
    request = parent.get("/api/requests/ask").json()
    assert request["message"] == "One round?"
    assert request["reason"] == d["reason"] and request["parent_note"] == llm.answer[2]
    parent.post("/api/requests/ask/approve", json={"always": True, "reason": "For the class game."})
    assert check(parent, tok, GAME)["decision"] == "allow"
    assert len(llm.calls) == 1 and not llm.memory_calls
    set_policy(parent, "Games", limits=[{"period": "day", "block_after_minutes": 0}])
    assert check(parent, tok, GAME)["decision"] == "block"
    set_policy(parent, "Everything", schedule=[{**ALL_DAY, "action": "block"}])
    assert check(parent, tok, EDU)["decision"] == "block"
    set_policy(parent, "Games", enabled=False)
    assert check(parent, tok, GAME)["decision"] == "block"
    assert len(llm.calls) == 1


def test_recheck_continued_challenge(parent: TestClient, clock: FrozenClock, llm: FakeLlm) -> None:
    kid = add_kid(parent)["id"]
    _, tok = pair_device(parent, kid)
    parent.patch("/api/settings", json={"default_web_action": "llm", "cache_minutes": 90})
    cfg = parent.get("/api/device/v1/config", headers=bearer(tok)).json()
    assert cfg["timing"]["max_ttl_seconds"] == 5400
    llm.answer = ("challenge", "This video contains a dangerous stunt.", "The video shows a rooftop jump.")
    d = check(parent, tok, GAME)
    assert d["decision"] == "challenge" and d["ttl_seconds"] == 5400
    parent.post(
        "/api/device/v1/challenge-responses",
        headers=bearer(tok),
        json={
            "id": "ok",
            "check_id": d["check_id"],
            "subject": GAME,
            "choice": "continue",
            "at": fmt_ts(clock.now()),
        },
    )
    clock.advance(minutes=30)
    follow = check(parent, tok, GAME)
    assert follow["decision"] == "allow" and follow["reason"] is None
    assert follow["ttl_seconds"] == 3600
    entries = parent.get(f"/api/kids/{kid}/timeline").json()["entries"]
    assert len(entries) == 1 and entries[0]["type"] == "challenge"
    assert entries[0]["check_id"] == d["check_id"] and entries[0]["parent_note"] == llm.answer[2]
    assert check(parent, tok, EDU)["decision"] == "challenge"
    set_policy(parent, "Everything", schedule=[{**ALL_DAY, "action": "block"}])
    assert check(parent, tok, GAME)["decision"] == "block"
    set_policy(parent, "Everything", enabled=False)
    clock.advance(minutes=60)
    assert check(parent, tok, GAME)["decision"] == "challenge"


def test_repeated_loss_of_contact(
    parent: TestClient, st: AppState, clock: FrozenClock, pushes: Pushes
) -> None:
    subscribe(parent)
    did, tok = pair_device(parent, add_kid(parent)["id"])
    parent.patch("/api/settings", json={"silent_after_minutes": 10})
    for minutes in (11, 11, 245):
        clock.advance(minutes=minutes)
        tick(st)
        assert device(parent, did)["status"] == "silent"
        assert len(pushes) == (2 if minutes == 245 else 1)
        parent.post("/api/device/v1/heartbeat", json={}, headers=bearer(tok))
        assert device(parent, did)["open_alerts"] == []


def test_device_unlock_and_early_relock(parent: TestClient, published: list[Any], clock: FrozenClock) -> None:
    kid = add_kid(parent)["id"]
    did, first = pair_device(parent, kid)
    other, second = pair_device(parent, kid, "Other")
    subject = {"kind": "app", "bundle_id": "guardian.unlock"}
    parent.post(
        "/api/device/v1/access-requests", headers=bearer(first), json={"id": "unlock", "subject": subject}
    )
    published.clear()
    response = parent.post("/api/requests/unlock/approve", json={"minutes": 25}).json()
    grant = response["grant"]["id"]
    assert check(parent, first, SAFARI)["decision"] == "allow"
    assert check(parent, second, SAFARI)["decision"] == "block"
    assert not any(channel == f"device:{other}" for channel, _, _ in published)
    assert (f"device:{did}", "invalidate_cache", {"all": True}) in published
    published.clear()
    assert parent.delete(f"/api/grants/{grant}").status_code == 204
    assert (f"device:{did}", "invalidate_cache", {"all": True}) in published
    assert check(parent, first, SAFARI)["decision"] == "block"
    relock = {"type": "relocked", "id": "old-relock", "at": fmt_ts(clock.now())}
    clock.advance(minutes=2)
    assert parent.post(f"/api/kids/{kid}/unlock", json={"minutes": 45}).is_success
    parent.post("/api/device/v1/events", headers=bearer(first), json={"events": [relock]})
    assert check(parent, first, SAFARI)["decision"] == "allow"
    assert check(parent, second, SAFARI)["decision"] == "allow"
    published.clear()
    assert parent.delete(f"/api/kids/{kid}/unlock").status_code == 204
    for device_id, token in [(did, first), (other, second)]:
        assert (f"device:{device_id}", "invalidate_cache", {"all": True}) in published
        assert parent.get("/api/device/v1/config", headers=bearer(token)).json()["unlocked_until"] is None
        assert check(parent, token, SAFARI)["decision"] == "block"


def test_ai_exception_cannot_bypass_a_browser_block_or_cover_other_pages(
    parent: TestClient, llm: FakeLlm
) -> None:
    kid = add_kid(parent)["id"]
    _, tok = pair_device(parent, kid)
    parent.patch("/api/settings", json={"default_web_action": "llm"})
    llm.answer = ("block", "This game shows dangerous stunts.", "The game rewards unsafe actions.")
    browser = {"kind": "app", "bundle_id": "com.test.newbrowser", "is_browser": True}
    for rid, subject in [("browser", browser), ("page", GAME)]:
        d = check(parent, tok, subject)
        assert d["decision"] == "block"
        parent.post(
            "/api/device/v1/access-requests",
            headers=bearer(tok),
            json={"id": rid, "check_id": d["check_id"], "subject": subject},
        )
        assert parent.post(f"/api/requests/{rid}/approve", json={"always": True}).is_success
    assert check(parent, tok, browser)["decision"] == "block"
    assert check(parent, tok, GAME)["decision"] == "allow"
    assert check(parent, tok, {**GAME, "url": GAME["url"] + "-two"})["decision"] == "block"
    parent.patch("/api/settings", json={"default_web_action": "block"})
    assert check(parent, tok, GAME)["decision"] == "block"
    assert len(llm.calls) == 2


def test_a_repeated_prompt_and_one_response_have_one_history_entry(
    parent: TestClient, clock: FrozenClock
) -> None:
    kid = add_kid(parent)["id"]
    _, first = pair_device(parent, kid)
    _, second = pair_device(parent, kid, "Other")
    parent.patch("/api/settings", json={"default_web_action": "challenge"})
    for _ in range(4):
        check(parent, first, GAME)
        clock.advance(seconds=3)
    d = check(parent, first, GAME)
    path = f"/api/kids/{kid}/timeline"
    assert parent.get(path).json()["entries"][0]["count"] == 5
    parent.post(
        "/api/device/v1/challenge-responses",
        headers=bearer(first),
        json={
            "id": "answer",
            "choice": "continue",
            "check_id": d["check_id"],
            "subject": GAME,
            "at": fmt_ts(clock.now()),
        },
    )
    assert check(parent, first, GAME)["decision"] == "allow"
    assert check(parent, second, GAME)["decision"] == "challenge"
    entries = parent.get(path).json()["entries"]
    assert sorted((e["type"], e["count"]) for e in entries) == [("challenge", 1), ("decision", 1)]
    assert parent.get(path + "?types=decision").json()["entries"][-1]["count"] == 5


def test_unlock_during_an_ai_review(
    parent: TestClient, st: AppState, llm: FakeLlm, monkeypatch: pytest.MonkeyPatch, pushes: Pushes
) -> None:
    kid = add_kid(parent)["id"]
    did, token = pair_device(parent, kid)
    subscribe(parent)
    parent.patch("/api/settings", json={"default_web_action": "llm"})

    async def decide(payload: dict[str, Any]) -> LlmDecision:
        with session_scope(st.sessions) as db:
            device = db.get(Device, did)
            assert device is not None
            device.unlocked_until = st.clock.now() + timedelta(minutes=10)
        return LlmDecision("block_ask", "This game shows dangerous stunts.", "Check the stunts.", "test", 0)

    monkeypatch.setattr(llm, "decide", decide)
    d = check(parent, token, GAME)
    assert (d["decision"], d["source"], d["ttl_seconds"]) == ("allow", "grant", 600)
    assert not pushes
    assert parent.get("/api/requests").json() == []


def test_remember_continue_per_app_window(parent: TestClient, llm: FakeLlm, clock: FrozenClock) -> None:
    kid = add_kid(parent)["id"]
    _, tok = pair_device(parent, kid)
    parent.patch("/api/settings", json={"default_app_action": "llm"})
    llm.answer = ("challenge", "This asks AI to do your homework.", "The title asks for a full essay.")
    app = {"kind": "app", "bundle_id": "com.openai.chat"}
    for i, title in enumerate(["History", "Maths"]):
        subject = {**app, "window_title": title}
        d = check(parent, tok, subject)
        assert d["decision"] == "challenge"
        assert parent.post(
            "/api/device/v1/challenge-responses",
            headers=bearer(tok),
            json={
                "id": f"answer-{i}",
                "choice": "continue",
                "check_id": d["check_id"],
                "subject": subject,
                "at": fmt_ts(clock.now()),
            },
        ).is_success
        clock.advance(minutes=3)
    assert check(parent, tok, {**app, "window_title": "History"})["decision"] == "allow"
    assert check(parent, tok, {**app, "window_title": "French"})["decision"] == "challenge"
