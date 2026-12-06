from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pcserver.app import create_app
from pcserver.auth.sessions import COOKIE, create_session
from pcserver.clock import FrozenClock
from pcserver.config import REPO_ROOT, Config
from pcserver.db import session_scope
from pcserver.llm.client import LlmDecision
from pcserver.models import Adult
from pcserver.state import AppState

CONTRACTS = REPO_ROOT / "contracts" / "device" / "v1"
START = datetime(2026, 12, 3, 18, 4, 5, 123000, tzinfo=UTC)  # contract examples time (a Thursday)


class FakeLlm:
    model = "fake-model"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.memory_calls: list[dict[str, Any]] = []
        self.delay = 0.0
        self.fail = False
        self.answer: tuple[str, str, str] = ("allow", "Science and engineering video. Enjoy!", "Educational.")
        self.by_channel: dict[str, tuple[str, str, str]] = {}

    async def decide(self, payload: dict[str, Any]) -> LlmDecision:
        self.calls.append(payload)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("LLM down")
        meta = payload["subject"].get("meta") or {}
        d, r, n = self.by_channel.get(meta.get("channel_name", ""), self.answer)
        return LlmDecision(d, r, n, self.model, int(self.delay * 1000))

    async def summarize_memory(self, payload: dict[str, Any]) -> str:
        self.memory_calls.append(payload)
        if self.fail:
            raise RuntimeError("LLM down")
        cur = str(payload.get("current_summary") or "").strip()
        ev = payload["event"]
        line = f"- {ev['outcome']}: {ev['subject']['label']}"
        if ev.get("parent_reason"):
            line += f" ({ev['parent_reason']})"
        return f"{cur}\n{line}".strip()


class Pushes(list[dict[str, Any]]):
    def transport(self, info: dict[str, Any], data: str, _key: str, _claims: dict[str, str]) -> int:
        self.append({"endpoint": info["endpoint"], **json.loads(data)})
        return 410 if "gone" in info["endpoint"] else 201


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(START)


@pytest.fixture(autouse=True)
def no_page_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never fetch real pages or icons. A test sets its own fake fetch."""
    import httpx

    from pcserver import enrich
    from pcserver.api import icons

    async def refuse(url: str) -> str:
        raise httpx.ConnectError(f"no network in tests: {url}")

    async def refuse_icon(_url: str, _max_bytes: int) -> tuple[bytes, str] | None:
        return None

    monkeypatch.setattr(enrich, "fetch_text", refuse)
    monkeypatch.setattr(icons, "fetch_url", refuse_icon)


@pytest.fixture
def llm() -> FakeLlm:
    return FakeLlm()


@pytest.fixture
def pushes() -> Pushes:
    return Pushes()


@pytest.fixture
def app(
    tmp_path: Path, clock: FrozenClock, llm: FakeLlm, pushes: Pushes, monkeypatch: pytest.MonkeyPatch
) -> FastAPI:
    monkeypatch.delenv("TZ", raising=False)
    cfg = Config(public_url="http://localhost:5173", data_dir=tmp_path / "data", web_dist=tmp_path / "web")
    return create_app(cfg, clock, llm_client=llm, push_transport=pushes.transport, background=False)


@pytest.fixture
def st(app: FastAPI) -> AppState:
    return app.state.pc


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def published(st: AppState) -> list[tuple[str, str, dict[str, Any]]]:
    """Records every hub event (channel, event, data)."""
    out: list[tuple[str, str, dict[str, Any]]] = []
    orig = st.hub.publish

    def rec(channel: str, event: str, data: dict[str, Any]) -> None:
        out.append((channel, event, data))
        orig(channel, event, data)

    st.hub.publish = rec  # type: ignore[method-assign]
    return out


def login(client: TestClient, st: AppState, name: str = "Vincent") -> str:
    with session_scope(st.sessions) as db:
        a = Adult(name=name, created_at=st.clock.now())
        db.add(a)
        db.flush()
        token = create_session(db, a.id, "pytest", st.clock.now())
        adult_id = a.id
    client.cookies.set(COOKIE, token)
    return adult_id


@pytest.fixture
def parent(client: TestClient, st: AppState) -> TestClient:
    login(client, st)
    return client


def add_kid(client: TestClient, name: str = "Alice", birthdate: str = "2014-05-12") -> dict[str, Any]:
    r = client.post(
        "/api/kids", json={"name": name, "birthdate": birthdate, "instructions": "Likes science."}
    )
    assert r.status_code == 201, r.text
    return r.json()


def pair_device(
    client: TestClient, kid_id: str, name: str = "Alice MacBook", platform: str = "macos"
) -> tuple[str, str]:
    """Returns (device_id, bearer token)."""
    r = client.post(f"/api/kids/{kid_id}/devices", json={"name": name, "platform": platform})
    assert r.status_code == 201, r.text
    code = r.json()["code"]
    r = client.post(
        "/api/device/v1/pair",
        json={"code": code.lower(), "platform": platform, "os_version": "27.2", "client_version": "1.0.0"},
    )
    assert r.status_code == 200, r.text
    return r.json()["device_id"], r.json()["device_token"]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def group_id(client: TestClient, name: str) -> str:
    return next(g["id"] for g in client.get("/api/groups").json() if g["name"] == name)


def set_policy(client: TestClient, group: str, **policy: Any) -> dict[str, Any]:
    g = next(g for g in client.get("/api/groups").json() if g["name"] == group)
    body = {"enabled": True, "all_kids": True, "kid_ids": [], "schedule": [], "limits": [], **policy}
    if g["policies"]:
        r = client.put(f"/api/policies/{g['policies'][0]['id']}", json=body)
    else:
        r = client.post(f"/api/groups/{g['id']}/policies", json=body)
    assert r.status_code in (200, 201), r.text
    return r.json()


class LiveServer:
    def __init__(self, app: FastAPI) -> None:
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on")
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> str:
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                break
            time.sleep(0.02)
        port = self.server.servers[0].sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}"

    def __exit__(self, *_a: object) -> None:
        self.server.should_exit = True
        self.thread.join(5)


def read_sse(lines: Iterator[str], n: int, timeout: float = 5.0) -> list[tuple[str, dict[str, Any]]]:
    """Read n events from an SSE line iterator."""
    out: list[tuple[str, dict[str, Any]]] = []
    event = None
    t0 = time.monotonic()
    for line in lines:
        if line.startswith("event: "):
            event = line[7:]
        elif line.startswith("data: ") and event:
            out.append((event, json.loads(line[6:])))
            event = None
            if len(out) >= n:
                break
        if time.monotonic() - t0 > timeout:
            break
    return out
