"""Device protocol contract tests: every file in contracts/device/v1 is exercised."""

from __future__ import annotations

import json
import re
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from pcserver.clock import FrozenClock
from pcserver.db import session_scope
from pcserver.models import Device, Kid, KidMessage, Settings, UnlockCode
from pcserver.security import sha256
from pcserver.state import AppState

from .conftest import CONTRACTS, FakeLlm, LiveServer, bearer, read_sse, set_policy

TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
VOLATILE = {
    "check_id",
    "request_id",
    "device_id",
    "device_token",
    "id",
    "server_time",
    "expires_at",
    "ends_at",
    "until",
    "message_id",
    "created_at",
}


def load(name: str) -> dict[str, Any]:
    return json.loads((CONTRACTS / name).read_text())


def same_shape(expected: Any, actual: Any, path: str = "") -> None:
    """Same keys and types everywhere; equal values except volatile fields (ids, times)."""
    if isinstance(expected, dict):
        assert isinstance(actual, dict), path
        assert set(expected) == set(actual), f"{path}: {set(expected) ^ set(actual)}"
        for k, v in expected.items():
            same_shape(v, actual[k], f"{path}.{k}")
    elif isinstance(expected, list):
        assert isinstance(actual, list) and len(expected) == len(actual), path
        for i, (e, a) in enumerate(zip(expected, actual, strict=True)):
            same_shape(e, a, f"{path}[{i}]")
    elif path.rsplit(".", 1)[-1] in VOLATILE:
        assert type(expected) is type(actual), path
        if isinstance(expected, str) and TS.match(expected):
            assert TS.match(actual), f"{path}: {actual}"
    else:
        assert expected == actual, f"{path}: {expected!r} != {actual!r}"


def test_all_contract_files_are_covered() -> None:
    covered = {
        "pair.json", "pair-ipados.json", "pair-invalid.json", "config.json", "check-app.json",
        "check-web-youtube.json", "check-llm-timeout.json", "usage.json", "events.json", "heartbeat.json",
        "error-revoked.json", "challenge-response.json", "access-request.json", "access-request-get.json",
        "stream.json", "check-app-browser.json", "usage-background.json", "check-app-process.json",
        "unlock.json", "message-respond.json",
    }  # fmt: skip
    assert {p.name for p in Path(CONTRACTS).glob("*.json")} == covered


@pytest.fixture
def paired(client: TestClient, st: AppState) -> dict[str, Any]:
    """Kid Alice + device Alice MacBook paired with the contract code; config_version 42."""
    with session_scope(st.sessions) as db:
        kid = Kid(name="Alice", instructions="", created_at=st.clock.now())
        db.add(kid)
        db.flush()
        d = Device(
            kid_id=kid.id,
            name="Alice MacBook",
            pairing_code_hash=sha256("7KQM4XPN"),
            pairing_expires_at=st.clock.now() + timedelta(minutes=15),
            created_at=st.clock.now(),
            last_state={},
        )
        db.add(d)
        s = db.get(Settings, 1)
        assert s is not None
        s.config_version = 42
    c = load("pair.json")
    r = client.post(c["path"], json=c["request"])
    assert r.status_code == c["response"]["status"], r.text
    same_shape(c["response"]["body"], r.json())
    return {
        "token": r.json()["device_token"],
        "device_id": r.json()["device_id"],
        "kid_id": r.json()["kid"]["id"],
    }


def call(client: TestClient, name: str, token: str | None) -> Any:
    c = load(name)
    r = client.request(c["method"], c["path"], json=c.get("request"), headers=bearer(token) if token else {})
    assert r.status_code == c["response"]["status"], r.text
    if "body" in c["response"]:
        same_shape(c["response"]["body"], r.json())
    else:
        assert r.content == b""
    return r


def test_pair_invalid(client: TestClient) -> None:
    call(client, "pair-invalid.json", None)


def test_pair_ipados(client: TestClient, st: AppState) -> None:
    with session_scope(st.sessions) as db:
        kid = Kid(name="Alice", instructions="", created_at=st.clock.now())
        db.add(kid)
        db.flush()
        d = Device(
            kid_id=kid.id,
            name="Alice iPad",
            platform="ipados",
            pairing_code_hash=sha256("7KQM4XPN"),
            pairing_expires_at=st.clock.now() + timedelta(minutes=15),
            created_at=st.clock.now(),
            last_state={},
        )
        db.add(d)
    r = call(client, "pair-ipados.json", None)
    with session_scope(st.sessions) as db:
        stored = db.get(Device, r.json()["device_id"])
        assert stored is not None
        assert stored.platform == "ipados"
        assert stored.hardware_model == "iPad16,6"


def test_pair_code_single_use(client: TestClient, paired: dict[str, Any]) -> None:
    c = load("pair.json")
    r = client.post(c["path"], json=c["request"])
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "code_invalid"


def test_unlock(client: TestClient, st: AppState, paired: dict[str, Any]) -> None:
    with session_scope(st.sessions) as db:
        db.add(
            UnlockCode(
                kid_id=paired["kid_id"],
                code_hash=sha256("482913"),
                minutes=15,
                created_at=st.clock.now(),
                expires_at=st.clock.now() + timedelta(minutes=10),
            )
        )
    call(client, "unlock.json", paired["token"])
    c = load("unlock.json")
    r = client.post(c["path"], json=c["request"], headers=bearer(paired["token"]))
    assert r.status_code == 404 and r.json()["error"]["code"] == "code_invalid"  # single use


def test_message_respond(client: TestClient, st: AppState, paired: dict[str, Any]) -> None:
    with session_scope(st.sessions) as db:
        db.add(
            KidMessage(
                id="0193a6c7-0000-7000-8000-000000000010",
                kid_id=paired["kid_id"],
                sender_name="Vincent",
                body="Dinner in 5 minutes!",
                created_at=st.clock.now(),
                expires_at=st.clock.now() + timedelta(hours=24),
            )
        )
    call(client, "message-respond.json", paired["token"])
    call(client, "message-respond.json", paired["token"])  # idempotent


def test_config(client: TestClient, paired: dict[str, Any]) -> None:
    call(client, "config.json", paired["token"])


def test_check_app(
    client: TestClient, parent: TestClient, paired: dict[str, Any], st: AppState, clock: FrozenClock
) -> None:
    set_policy(
        parent,
        "AI chat",
        limits=[{"period": "day", "challenge_after_minutes": 30, "block_after_minutes": 50}],
    )
    u = {
        "sent_at": clock.now().isoformat(),
        "segments": [
            {
                "id": "seg-ai-1",
                "subject": {"kind": "web", "url": "https://chatgpt.com/c/1", "title": "Chat"},
                "started_at": (clock.now() - timedelta(minutes=60)).isoformat(),
                "ended_at": (clock.now() - timedelta(minutes=15)).isoformat(),
                "open": False,
            }
        ],
    }
    assert client.post("/api/device/v1/usage", json=u, headers=bearer(paired["token"])).status_code == 200
    call(client, "check-app.json", paired["token"])


def test_check_web_youtube_llm(
    client: TestClient, parent: TestClient, paired: dict[str, Any], llm: FakeLlm
) -> None:
    set_policy(
        parent,
        "Video streaming",
        schedule=[{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "llm"}],
    )
    call(client, "check-web-youtube.json", paired["token"])
    assert len(llm.calls) == 1
    payload = llm.calls[0]
    assert payload["kid"] == {"name": "Alice", "age": None, "instructions": ""}
    assert payload["subject"]["meta"]["channel_name"] == "Mark Rober"
    assert payload["matched_groups"] == ["Video streaming"]
    # Cached: no second call.
    call(client, "check-web-youtube.json", paired["token"])
    assert len(llm.calls) == 1


def test_check_llm_timeout_then_invalidate(
    client: TestClient,
    parent: TestClient,
    paired: dict[str, Any],
    llm: FakeLlm,
    st: AppState,
    published: list[tuple[str, str, dict[str, Any]]],
) -> None:
    set_policy(
        parent,
        "Video streaming",
        schedule=[{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "llm"}],
    )
    parent.patch("/api/settings", json={"llm_wait_seconds": 1})
    llm.delay = 1.5
    llm.by_channel["MrBeast"] = ("block", "Too much stunts today.", "Binge content.")
    call(client, "check-llm-timeout.json", paired["token"])
    key = load("check-llm-timeout.json")["response"]["body"]["subject_key"]
    for _ in range(100):
        if any(e == "invalidate_cache" and d.get("keys") == [key] for _c, e, d in published):
            break
        time.sleep(0.05)
    assert (f"device:{paired['device_id']}", "invalidate_cache", {"keys": [key]}) in published
    c = load("check-llm-timeout.json")
    r = client.post(c["path"], json=c["request"], headers=bearer(paired["token"])).json()
    assert (r["decision"], r["source"], r["reason"], r["llm_pending"]) == (
        "block",
        "llm",
        "Too much stunts today.",
        False,
    )
    assert len(llm.calls) == 1


def test_usage(client: TestClient, paired: dict[str, Any]) -> None:
    call(client, "usage.json", paired["token"])
    call(client, "usage.json", paired["token"])  # idempotent


def test_usage_background(client: TestClient, paired: dict[str, Any]) -> None:
    call(client, "usage-background.json", paired["token"])


def test_check_app_process(
    client: TestClient, parent: TestClient, paired: dict[str, Any], clock: FrozenClock
) -> None:
    """A terminal command is matched by the seeded "AI chat" `process` matcher and counts for its limits."""
    set_policy(
        parent,
        "AI chat",
        limits=[{"period": "day", "challenge_after_minutes": 30, "block_after_minutes": 50}],
    )
    c = load("check-app-process.json")
    u = {
        "sent_at": clock.now().isoformat(),
        "segments": [
            {
                "id": "seg-cli-1",
                "subject": c["request"]["subject"],
                "started_at": (clock.now() - timedelta(minutes=60)).isoformat(),
                "ended_at": (clock.now() - timedelta(minutes=15)).isoformat(),
                "open": False,
            }
        ],
    }
    assert client.post("/api/device/v1/usage", json=u, headers=bearer(paired["token"])).status_code == 200
    call(client, "check-app-process.json", paired["token"])


def test_check_app_browser(client: TestClient, paired: dict[str, Any]) -> None:
    """An unlisted app that opens https URLs is blocked by the seeded "Other browsers" group."""
    call(client, "check-app-browser.json", paired["token"])


def test_events(client: TestClient, paired: dict[str, Any]) -> None:
    call(client, "events.json", paired["token"])
    call(client, "events.json", paired["token"])


def test_heartbeat(client: TestClient, paired: dict[str, Any]) -> None:
    call(client, "heartbeat.json", paired["token"])


def test_challenge_response(client: TestClient, paired: dict[str, Any]) -> None:
    call(client, "challenge-response.json", paired["token"])
    call(client, "challenge-response.json", paired["token"])


def test_access_request_and_get(
    client: TestClient, parent: TestClient, paired: dict[str, Any], clock: FrozenClock
) -> None:
    r = call(client, "access-request.json", paired["token"])
    assert r.json()["expires_at"] == "2026-12-03T19:04:05.123Z"
    call(client, "access-request.json", paired["token"])  # same id, same request
    rid = r.json()["request_id"]
    a = parent.post(f"/api/requests/{rid}/approve", json={"minutes": 60})
    assert a.status_code == 200, a.text
    assert a.json()["grant"]["scope"] == {"kind": "app", "value": "com.apple.Safari", "label": "Safari"}
    call(client, "access-request-get.json", paired["token"])


def test_error_revoked(client: TestClient, parent: TestClient, paired: dict[str, Any]) -> None:
    assert parent.delete(f"/api/devices/{paired['device_id']}").status_code == 204
    call(client, "error-revoked.json", paired["token"])


def test_unknown_token(client: TestClient) -> None:
    r = client.post("/api/device/v1/heartbeat", json={}, headers=bearer("dt_nope"))
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "device_unknown"


def test_stream_events(app: Any, st: AppState, clock: FrozenClock) -> None:
    """Real server: the stream emits every contract event with the contract keys."""
    contract = load("stream.json")
    with TestClient(app) as tc:
        from .conftest import login

        login(tc, st)
        with session_scope(st.sessions) as db:
            db.get(Settings, 1).config_version = 42  # type: ignore[union-attr]
        kid = tc.post("/api/kids", json={"name": "Alice"}).json()
        dev = tc.post(f"/api/kids/{kid['id']}/devices", json={"name": "Mac"}).json()
        token = tc.post("/api/device/v1/pair", json={"code": dev["code"], "platform": "macos"}).json()[
            "device_token"
        ]
        cookie = dict(tc.cookies)
    st.sse_ping_seconds = 0.2
    with LiveServer(app) as base, httpx.Client(base_url=base, timeout=10) as h:
        h.cookies.update(cookie)
        with h.stream("GET", contract["path"], headers=bearer(token)) as s:
            lines = s.iter_lines()
            got = read_sse(lines, 1)
            # Trigger each server event.
            areq = h.post(
                "/api/device/v1/access-requests",
                json={
                    "id": "req-1",
                    "subject": {"kind": "app", "bundle_id": "com.apple.Safari", "app_name": "Safari"},
                },
                headers=bearer(token),
            ).json()
            h.post(f"/api/requests/{areq['request_id']}/approve", json={"minutes": 61})
            h.patch("/api/settings", json={"idle_seconds": 300})
            msg = h.post(
                "/api/messages", json={"kid_ids": [kid["id"]], "body": "Dinner in 5 minutes!"}
            ).json()[0]
            h.delete(f"/api/messages/{msg['id']}")
            h.delete(f"/api/devices/{dev['device']['id']}")
            got += read_sse(lines, 6)
    names = [e for e, _ in got]
    assert names[0] == "hello"
    assert set(names) == {e["event"] for e in contract["events"]}, names
    by_name = {e["event"]: e["data"] for e in contract["events"] if e["event"] != "invalidate_cache"}
    for e, d in got:
        if e in by_name:
            same_shape(by_name[e], d)
        else:
            assert d == {"all": True} or "keys" in d
