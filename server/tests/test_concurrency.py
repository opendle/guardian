"""Parallel requests that create the same rows (subject, segment, event, request) must not fail."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from pcserver.clock import fmt_ts
from pcserver.db import session_scope
from pcserver.models import AccessRequest, DeviceEvent, Segment, Subject, UsageNotification
from pcserver.state import AppState
from pcserver.subjects import SubjectIn, to_info, upsert_subject

from .conftest import FakeLlm, LiveServer, add_kid, bearer, login, pair_device

N = 16


def test_upsert_subject_two_sessions(st: AppState) -> None:
    info = to_info(SubjectIn(kind="app", bundle_id="com.race.app", app_name="Race"))
    barrier = threading.Barrier(N)

    def one(_: int) -> str:
        barrier.wait()
        with session_scope(st.sessions) as db:
            return upsert_subject(db, info, st.clock.now()).id

    with ThreadPoolExecutor(N) as ex:
        ids = set(ex.map(one, range(N)))
    assert len(ids) == 1


def test_parallel_device_requests(app: FastAPI, st: AppState) -> None:
    with TestClient(app) as tc:
        login(tc, st)
        kid = add_kid(tc)
        tokens = [pair_device(tc, kid["id"], f"Mac {i}")[1] for i in range(2)]
    now = st.clock.now()
    barrier = threading.Barrier(N)

    def one(i: int) -> list[int]:
        tok = tokens[i % 2]
        subj = {"kind": "web", "url": "https://new.example/page", "title": "New"}
        seg = {
            "id": "seg-same",
            "subject": subj,
            "started_at": fmt_ts(now),
            "ended_at": fmt_ts(now),
            "open": True,
        }
        ev = {"id": f"ev-{i % 2}", "type": "wake", "at": fmt_ts(now), "data": {}}
        calls: list[tuple[str, dict[str, Any]]] = [
            ("/api/device/v1/check", {"subject": subj}),
            ("/api/device/v1/usage", {"segments": [seg]}),
            ("/api/device/v1/events", {"events": [ev]}),
            ("/api/device/v1/access-requests", {"id": f"req-{i % 2}", "subject": subj}),
            (
                "/api/device/v1/challenge-responses",
                {"id": f"ch-{i % 2}", "subject": subj, "choice": "go_back", "at": fmt_ts(now)},
            ),
        ]
        barrier.wait()
        with httpx.Client(base_url=base, timeout=30) as h:
            return [h.post(path, json=body, headers=bearer(tok)).status_code for path, body in calls]

    with LiveServer(app) as base, ThreadPoolExecutor(N) as ex:
        results = list(ex.map(one, range(N)))
    assert all(code < 500 for r in results for code in r), results
    with session_scope(st.sessions) as db:
        assert (
            db.scalar(
                select(func.count()).select_from(Subject).where(Subject.key == "web:https://new.example/page")
            )
            == 1
        )
        assert db.scalar(select(func.count()).select_from(Segment)) == 1
        assert db.scalar(select(func.count()).select_from(DeviceEvent)) == 2
        assert db.scalar(select(func.count()).select_from(AccessRequest)) == 2


def test_parallel_ai_requests_for_same_service(app: FastAPI, st: AppState, llm: FakeLlm) -> None:
    llm.answer = (
        "block_ask",
        "This video shows a dangerous stunt.",
        "Confirm if the lesson needs this stunt video.",
    )
    with TestClient(app) as tc:
        login(tc, st)
        kid = add_kid(tc)
        tokens = [pair_device(tc, kid["id"], f"Mac {i}")[1] for i in range(2)]
        assert tc.patch("/api/settings", json={"default_web_action": "llm"}).is_success
    barrier = threading.Barrier(len(tokens))

    def check(i: int) -> dict[str, Any]:
        subject = {"kind": "web", "url": f"https://video.example/{i}", "title": "Lesson"}
        barrier.wait()
        with httpx.Client(base_url=base, timeout=30) as h:
            return (
                h.post("/api/device/v1/check", json={"subject": subject}, headers=bearer(tokens[i]))
                .raise_for_status()
                .json()
            )

    with LiveServer(app) as base, ThreadPoolExecutor(len(tokens)) as ex:
        results = list(ex.map(check, range(len(tokens))))
    assert all(result["decision"] == "block" for result in results)
    assert sum("request_id" in result for result in results) == 1
    with session_scope(st.sessions) as db:
        assert db.scalar(select(func.count()).select_from(AccessRequest)) == 1
        assert db.scalar(select(func.count()).select_from(UsageNotification)) == 1
