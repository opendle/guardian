from __future__ import annotations

import asyncio
import json
import socket
import urllib.error
import urllib.request
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy import select

from pcserver import tasks as tasks_mod
from pcserver.app import create_app
from pcserver.clock import FrozenClock, fmt_ts
from pcserver.config import Config
from pcserver.db import session_scope
from pcserver.device import routes as device_routes
from pcserver.hub import PARENTS, HubEvent, device_channel
from pcserver.llm.client import LlmDecision, LlmError
from pcserver.metrics import Metrics, MetricsMiddleware, MetricsServer
from pcserver.models import AccessRequest, Alert, Device, LlmAnswer, PushSubscription, Settings
from pcserver.rules.check import run_check
from pcserver.state import AppState
from pcserver.subjects import SubjectInfo

from .conftest import START, FakeLlm, add_kid, bearer, login, pair_device, set_policy

EXPECTED_METRICS = {
    "guardian_db_up",
    "guardian_db_size_bytes",
    "guardian_sse_connections",
    "guardian_llm_configured",
    "guardian_llm_inflight",
    "guardian_llm_cache_entries",
    "guardian_push_subscriptions",
    "guardian_kids_total",
    "guardian_devices",
    "guardian_open_alerts",
    "guardian_pending_access_requests",
    "guardian_oldest_pending_request_seconds",
    "guardian_process_start_time_seconds",
    "guardian_http_requests_total",
    "guardian_http_request_duration_seconds",
    "guardian_hub_dropped_events_total",
    "guardian_checks_total",
    "guardian_check_duration_seconds",
    "guardian_check_llm_pending_total",
    "guardian_llm_requests_total",
    "guardian_llm_request_duration_seconds",
    "guardian_push_deliveries_total",
    "guardian_maintenance_last_tick_timestamp_seconds",
    "guardian_maintenance_last_retention_timestamp_seconds",
    "guardian_maintenance_errors_total",
    "guardian_device_heartbeats_total",
    "guardian_device_usage_segments_total",
    "guardian_device_events_total",
    "guardian_rate_limited_total",
}


def _parse(st: AppState) -> dict[str, dict[tuple[tuple[str, str], ...], float]]:
    text = st.metrics.render().decode()
    out: dict[str, dict[tuple[tuple[str, str], ...], float]] = {}
    for fam in text_string_to_metric_families(text):
        for s in fam.samples:
            out.setdefault(s.name, {})[tuple(sorted(s.labels.items()))] = s.value
    return out


def _sample(
    parsed: dict[str, dict[tuple[tuple[str, str], ...], float]], name: str, **labels: str
) -> float | None:
    return parsed.get(name, {}).get(tuple(sorted(labels.items())))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_config_metrics_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("METRICS_HOST", raising=False)
    monkeypatch.delenv("METRICS_PORT", raising=False)
    cfg = Config.from_env()
    assert cfg.metrics_host == "127.0.0.1"
    assert cfg.metrics_port == 9108

    monkeypatch.setenv("METRICS_HOST", "0.0.0.0")
    monkeypatch.setenv("METRICS_PORT", "0")
    cfg2 = Config.from_env()
    assert cfg2.metrics_host == "0.0.0.0"
    assert cfg2.metrics_port == 0


def test_all_exported_metric_names(st: AppState) -> None:
    text = st.metrics.render().decode()
    assert "_total_total" not in text
    declared = {line.split()[2] for line in text.splitlines() if line.startswith("# TYPE ")}
    missing = EXPECTED_METRICS - declared
    assert not missing, f"missing metrics: {sorted(missing)}"


def test_metrics_server_http_and_shutdown(st: AppState) -> None:
    srv = MetricsServer(st.metrics, "127.0.0.1", 0)
    srv.start()
    try:
        port = srv.bound_port
        assert port > 0
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as r:
            assert r.status == 200
            assert r.read() == b"ok\n"
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=3) as r:
            assert r.status == 200
            assert "text/plain" in r.headers["Content-Type"]
            body = r.read().decode()
            assert "guardian_db_up 1.0" in body
            assert "guardian_process_start_time_seconds" in body
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/other", timeout=3)
        assert exc.value.code == 404
    finally:
        srv.stop()

    with pytest.raises(OSError):
        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1)


def test_lifespan_starts_and_stops_metrics_server(tmp_path: Path, clock: FrozenClock) -> None:
    port = _free_port()
    cfg = Config(
        public_url="http://localhost:5173",
        data_dir=tmp_path / "data",
        web_dist=tmp_path / "web",
        metrics_host="127.0.0.1",
        metrics_port=port,
    )
    app = create_app(cfg, clock, llm_client=None, background=True)
    with TestClient(app), urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=3) as r:
        assert r.status == 200
        assert "guardian_llm_configured 0.0" in r.read().decode()
    with pytest.raises(OSError):
        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1)


def test_lifespan_skips_metrics_server_when_disabled(tmp_path: Path, clock: FrozenClock) -> None:
    cfg = Config(
        public_url="http://localhost:5173",
        data_dir=tmp_path / "data",
        web_dist=tmp_path / "web",
        metrics_port=0,
    )
    app = create_app(cfg, clock, llm_client=None, background=True)
    with TestClient(app) as c:
        assert c.get("/healthz").status_code == 200


def test_healthz_ok_and_db_failure(client: TestClient, st: AppState, monkeypatch: pytest.MonkeyPatch) -> None:
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"ok": True}

    def broken_connect() -> Any:
        raise RuntimeError("sqlite broken")

    monkeypatch.setattr(st.engine, "connect", broken_connect)
    r2 = client.get("/healthz")
    assert r2.status_code == 503
    assert r2.json() == {"ok": False}

    parsed = _parse(st)
    assert _sample(parsed, "guardian_db_up") == 0.0
    assert _sample(parsed, "guardian_db_size_bytes", file="main") is not None


def test_http_middleware_counts_routes_errors_and_sse(app: FastAPI, st: AppState) -> None:
    @app.get("/api/_test_boom")
    def _boom() -> dict[str, str]:
        raise RuntimeError("boom")

    app.router.routes.insert(0, app.router.routes.pop())

    with TestClient(app, raise_server_exceptions=False) as c:
        assert c.get("/healthz").status_code == 200
        assert c.get("/kids/some-spa-path").status_code == 200
        assert c.post("/no-such-route").status_code == 405
        assert c.get("/api/kids").status_code == 401
        assert c.get("/api/_test_boom").status_code == 500
        # Unauthenticated SSE endpoints hit 401 and must not record duration histogram.
        assert c.get("/api/live").status_code == 401
        assert c.get("/api/device/v1/stream").status_code == 401

    parsed = _parse(st)
    assert (
        _sample(parsed, "guardian_http_requests_total", method="GET", route="/healthz", status_class="2xx")
        == 1.0
    )
    assert (
        _sample(parsed, "guardian_http_requests_total", method="GET", route="/static", status_class="2xx")
        == 1.0
    )
    assert (
        _sample(parsed, "guardian_http_requests_total", method="POST", route="/static", status_class="4xx")
        == 1.0
    )
    assert (
        _sample(parsed, "guardian_http_requests_total", method="GET", route="/api/kids", status_class="4xx")
        == 1.0
    )
    assert (
        _sample(
            parsed, "guardian_http_requests_total", method="GET", route="/api/_test_boom", status_class="5xx"
        )
        == 1.0
    )
    assert _sample(parsed, "guardian_http_request_duration_seconds_count", route="/healthz") == 1.0
    assert _sample(parsed, "guardian_http_request_duration_seconds_count", route="/static") == 2.0
    # SSE routes counted in requests_total but excluded from duration histogram.
    assert (
        _sample(parsed, "guardian_http_requests_total", method="GET", route="/api/live", status_class="4xx")
        == 1.0
    )
    assert (
        _sample(
            parsed,
            "guardian_http_requests_total",
            method="GET",
            route="/api/device/v1/stream",
            status_class="4xx",
        )
        == 1.0
    )
    assert _sample(parsed, "guardian_http_request_duration_seconds_count", route="/api/live") is None
    assert (
        _sample(parsed, "guardian_http_request_duration_seconds_count", route="/api/device/v1/stream") is None
    )

    # Unmatched route on an app without a catch-all falls back to "/unmatched".
    bare = FastAPI()
    bare_metrics = Metrics()
    bare.add_middleware(MetricsMiddleware, metrics=bare_metrics)
    with TestClient(bare) as c:
        assert c.get("/missing").status_code == 404
    bare_text = bare_metrics.render().decode()
    assert 'guardian_http_requests_total{method="GET",route="/unmatched",status_class="4xx"} 1.0' in bare_text


def test_check_and_llm_metrics(parent: TestClient, st: AppState, llm: FakeLlm, clock: FrozenClock) -> None:
    kid = add_kid(parent)
    _dev_id, token = pair_device(parent, kid["id"])
    headers = bearer(token)

    # 1. Default allow on an app.
    r = parent.post(
        "/api/device/v1/check",
        headers=headers,
        json={"subject": {"kind": "app", "bundle_id": "com.apple.TextEdit", "app_name": "TextEdit"}},
    )
    assert r.status_code == 200 and r.json()["decision"] == "allow"

    # 2. Rule block on Games.
    set_policy(
        parent, "Games", schedule=[{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "block"}]
    )
    r = parent.post(
        "/api/device/v1/check",
        headers=headers,
        json={
            "subject": {"kind": "app", "bundle_id": "com.mojang.minecraftlauncher", "app_name": "Minecraft"}
        },
    )
    assert r.status_code == 200 and r.json()["decision"] == "block"

    # 3. LLM challenge + cache hit on YouTube.
    set_policy(
        parent,
        "Video streaming",
        schedule=[{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "llm"}],
    )
    llm.answer = ("challenge", "Think before watching this video.", "Short entertainment clip.")
    yt_subject = {
        "kind": "web",
        "url": "https://www.youtube.com/watch?v=abc12345678",
        "host": "www.youtube.com",
        "title": "Cool Video",
        "meta": {"site": "youtube", "video_id": "abc12345678", "channel_name": "FunChannel"},
    }
    r1 = parent.post("/api/device/v1/check", headers=headers, json={"subject": yt_subject})
    assert r1.status_code == 200 and r1.json()["decision"] == "challenge"
    r2 = parent.post("/api/device/v1/check", headers=headers, json={"subject": yt_subject})
    assert r2.status_code == 200

    # 4. Preview (log=False) must NOT increment guardian_checks_total.
    before_checks = _sample(
        _parse(st), "guardian_checks_total", decision="allow", source="default", subject_kind="app"
    )
    asyncio.run(
        run_check(
            st,
            kid["id"],
            None,
            SubjectInfo(key="app:com.apple.TextEdit", kind="app", bundle_id="com.apple.TextEdit"),
            log=False,
        )
    )
    assert (
        _sample(_parse(st), "guardian_checks_total", decision="allow", source="default", subject_kind="app")
        == before_checks
    )

    # 5. LLM timeout -> llm_pending counter + llm timeout outcome.
    with session_scope(st.sessions) as db:
        s = db.get(Settings, 1)
        assert s is not None
        s.llm_wait_seconds = 0
    llm.delay = 0.05
    yt_slow = {
        "kind": "web",
        "url": "https://www.youtube.com/watch?v=slowvideo01",
        "host": "www.youtube.com",
        "title": "Slow Video",
        "meta": {"site": "youtube", "video_id": "slowvideo01"},
    }
    r_slow = parent.post("/api/device/v1/check", headers=headers, json={"subject": yt_slow})
    assert r_slow.status_code == 200 and r_slow.json()["llm_pending"] is True

    # 6. LLM parse_error and runtime error + summarize_memory outcomes.
    with session_scope(st.sessions) as db:
        s = db.get(Settings, 1)
        assert s is not None
        s.llm_wait_seconds = 5
    llm.delay = 0.0

    class FaultyLlm:
        model = "faulty"

        def __init__(self) -> None:
            self.mode = "parse"

        async def decide(self, payload: dict[str, Any]) -> LlmDecision:
            del payload
            if self.mode == "parse":
                raise LlmError("bad json")
            if self.mode == "json":
                raise json.JSONDecodeError("bad", "{", 0)
            raise RuntimeError("network")

        async def summarize_memory(self, payload: dict[str, Any]) -> str:
            del payload
            if self.mode == "ok":
                return "- Science videos are fine."
            if self.mode == "parse":
                raise LlmError("bad memory")
            raise RuntimeError("memory boom")

    faulty = FaultyLlm()
    st.llm.client = faulty

    for idx, mode in enumerate(("parse", "json", "error")):
        faulty.mode = mode
        r_err = parent.post(
            "/api/device/v1/check",
            headers=headers,
            json={
                "subject": {
                    "kind": "web",
                    "url": f"https://www.youtube.com/watch?v=err0000000{idx}",
                    "host": "www.youtube.com",
                }
            },
        )
        assert r_err.status_code == 200

    for mode in ("ok", "parse", "error"):
        faulty.mode = mode
        asyncio.run(
            st.llm.learn_from_decision(
                st,
                all_kids=False,
                kid_ids=[kid["id"]],
                event={"outcome": "approved", "parent_reason": f"reason {mode}"},
            )
        )

    parsed = _parse(st)
    assert (
        _sample(parsed, "guardian_checks_total", decision="allow", source="default", subject_kind="app")
        == 1.0
    )
    assert (
        _sample(parsed, "guardian_checks_total", decision="block", source="rule", subject_kind="app") == 1.0
    )
    assert (
        _sample(parsed, "guardian_checks_total", decision="challenge", source="llm", subject_kind="web")
        == 2.0
    )
    assert _sample(parsed, "guardian_check_duration_seconds_count", source="llm") == 2.0
    assert _sample(parsed, "guardian_check_llm_pending_total") == 1.0

    assert _sample(parsed, "guardian_llm_requests_total", operation="decide", outcome="ok") == 1.0
    assert _sample(parsed, "guardian_llm_requests_total", operation="decide", outcome="cache_hit") == 1.0
    assert _sample(parsed, "guardian_llm_requests_total", operation="decide", outcome="timeout") == 1.0
    assert _sample(parsed, "guardian_llm_requests_total", operation="decide", outcome="parse_error") == 2.0
    assert _sample(parsed, "guardian_llm_requests_total", operation="decide", outcome="error") == 1.0
    assert (_sample(parsed, "guardian_llm_request_duration_seconds_count", operation="decide") or 0) >= 4.0

    assert _sample(parsed, "guardian_llm_requests_total", operation="summarize_memory", outcome="ok") == 1.0
    assert (
        _sample(parsed, "guardian_llm_requests_total", operation="summarize_memory", outcome="parse_error")
        == 1.0
    )
    assert (
        _sample(parsed, "guardian_llm_requests_total", operation="summarize_memory", outcome="error") == 1.0
    )
    assert _sample(parsed, "guardian_llm_request_duration_seconds_count", operation="summarize_memory") == 3.0


def test_push_metrics_and_subscription_gauges(client: TestClient, st: AppState) -> None:
    adult_id = login(client, st)
    statuses = {
        "https://push.example/ok": 201,
        "https://push.example/gone": 410,
        "https://push.example/err": 500,
        "https://push.example/prune": 500,
    }
    st.push.transport = lambda info, _d, _k, _c: statuses[info["endpoint"]]
    st.push.sync = True

    with session_scope(st.sessions) as db:
        now = st.clock.now()
        db.add_all(
            [
                PushSubscription(
                    adult_id=adult_id,
                    endpoint="https://push.example/ok",
                    p256dh="k1",
                    auth="a1",
                    created_at=now,
                    failure_count=0,
                ),
                PushSubscription(
                    adult_id=adult_id,
                    endpoint="https://push.example/gone",
                    p256dh="k2",
                    auth="a2",
                    created_at=now,
                    failure_count=0,
                ),
                PushSubscription(
                    adult_id=adult_id,
                    endpoint="https://push.example/err",
                    p256dh="k3",
                    auth="a3",
                    created_at=now,
                    failure_count=0,
                ),
                PushSubscription(
                    adult_id=adult_id,
                    endpoint="https://push.example/prune",
                    p256dh="k4",
                    auth="a4",
                    created_at=now,
                    failure_count=19,
                ),
            ]
        )

    st.push.notify({"type": "test", "title": "hi", "body": "b", "url": "/", "tag": "t"}, adult_id)

    parsed = _parse(st)
    assert _sample(parsed, "guardian_push_deliveries_total", type="test", outcome="ok") == 1.0
    assert _sample(parsed, "guardian_push_deliveries_total", type="test", outcome="gone") == 1.0
    assert _sample(parsed, "guardian_push_deliveries_total", type="test", outcome="error") == 1.0
    assert _sample(parsed, "guardian_push_deliveries_total", type="test", outcome="pruned") == 1.0
    # After delivery: ok is active (failure_count=0), err is failing (failure_count=1), gone & prune deleted.
    assert _sample(parsed, "guardian_push_subscriptions", state="active") == 1.0
    assert _sample(parsed, "guardian_push_subscriptions", state="failing") == 1.0


def test_hub_connections_and_dropped_events(st: AppState) -> None:
    q_parent = st.hub.subscribe(PARENTS)
    q_dev1 = st.hub.subscribe(device_channel("dev-1"))
    q_dev2 = st.hub.subscribe(device_channel("dev-2"))

    parsed = _parse(st)
    assert _sample(parsed, "guardian_sse_connections", channel="parents") == 1.0
    assert _sample(parsed, "guardian_sse_connections", channel="device") == 2.0

    ev = HubEvent("ping", {})
    for _ in range(1002):
        st.hub._deliver(PARENTS, ev)
    for _ in range(1001):
        st.hub._deliver(device_channel("dev-1"), ev)

    st.hub.unsubscribe(PARENTS, q_parent)
    st.hub.unsubscribe(device_channel("dev-1"), q_dev1)
    st.hub.unsubscribe(device_channel("dev-2"), q_dev2)

    parsed2 = _parse(st)
    assert _sample(parsed2, "guardian_sse_connections", channel="parents") == 0.0
    assert _sample(parsed2, "guardian_sse_connections", channel="device") == 0.0
    assert _sample(parsed2, "guardian_hub_dropped_events_total", channel="parents") == 2.0
    assert _sample(parsed2, "guardian_hub_dropped_events_total", channel="device") == 1.0


def test_maintenance_metrics_and_errors(st: AppState, monkeypatch: pytest.MonkeyPatch) -> None:
    tasks_mod.tick(st)
    tasks_mod.retention(st)
    parsed = _parse(st)
    assert (_sample(parsed, "guardian_maintenance_last_tick_timestamp_seconds") or 0) > 0
    assert (_sample(parsed, "guardian_maintenance_last_retention_timestamp_seconds") or 0) > 0

    def fail_tick(_st: AppState) -> None:
        raise RuntimeError("tick boom")

    def fail_retention(_st: AppState) -> None:
        raise RuntimeError("retention boom")

    async def stop_sleep(_every: float) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(tasks_mod, "tick", fail_tick)
    monkeypatch.setattr(tasks_mod, "retention", fail_retention)
    monkeypatch.setattr(tasks_mod.asyncio, "sleep", stop_sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(tasks_mod.maintenance_loop(st, every=0.01))

    parsed2 = _parse(st)
    assert _sample(parsed2, "guardian_maintenance_errors_total", phase="tick") == 1.0
    assert _sample(parsed2, "guardian_maintenance_errors_total", phase="retention") == 1.0


def test_device_route_metrics_and_rate_limiting(
    parent: TestClient, st: AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    kid = add_kid(parent)
    dev_id, token = pair_device(parent, kid["id"])
    headers = bearer(token)

    # Heartbeat.
    r = parent.post("/api/device/v1/heartbeat", headers=headers, json={"state": {"screen": "active"}})
    assert r.status_code == 200

    # Usage segments (2 accepted).
    r = parent.post(
        "/api/device/v1/usage",
        headers=headers,
        json={
            "segments": [
                {
                    "id": "seg-1",
                    "subject": {"kind": "app", "bundle_id": "com.apple.Safari", "app_name": "Safari"},
                    "started_at": fmt_ts(START - timedelta(minutes=2)),
                    "ended_at": fmt_ts(START - timedelta(minutes=1)),
                },
                {
                    "id": "seg-2",
                    "subject": {"kind": "app", "bundle_id": "com.apple.Notes", "app_name": "Notes"},
                    "started_at": fmt_ts(START - timedelta(minutes=1)),
                    "ended_at": fmt_ts(START),
                },
            ]
        },
    )
    assert r.status_code == 200 and r.json()["accepted"] == 2

    # Device events: known type + unknown type normalized to "other".
    r = parent.post(
        "/api/device/v1/events",
        headers=headers,
        json={
            "events": [
                {"id": "ev-1", "type": "started", "at": fmt_ts(START)},
                {"id": "ev-2", "type": "custom_weird_event", "at": fmt_ts(START)},
            ]
        },
    )
    assert r.status_code == 200

    # Rate limits (use isolated limiters so global state is never polluted).
    monkeypatch.setattr(device_routes, "pair_limiter", device_routes._RateLimiter(1, 600))
    monkeypatch.setattr(device_routes, "unlock_limiter", device_routes._RateLimiter(1, 600))

    assert parent.post("/api/device/v1/pair", json={"code": "INVALID1"}).status_code == 404
    assert parent.post("/api/device/v1/pair", json={"code": "INVALID1"}).status_code == 429

    assert parent.post("/api/device/v1/unlock", headers=headers, json={"code": "000000"}).status_code == 404
    assert parent.post("/api/device/v1/unlock", headers=headers, json={"code": "000000"}).status_code == 429

    parsed = _parse(st)
    assert _sample(parsed, "guardian_device_heartbeats_total") == 1.0
    assert _sample(parsed, "guardian_device_usage_segments_total") == 2.0
    assert _sample(parsed, "guardian_device_events_total", type="started") == 1.0
    assert _sample(parsed, "guardian_device_events_total", type="other") == 1.0
    assert _sample(parsed, "guardian_rate_limited_total", endpoint="pair") == 1.0
    assert _sample(parsed, "guardian_rate_limited_total", endpoint="unlock") == 1.0
    assert _sample(parsed, "guardian_devices", platform="macos", status="online") == 1.0
    assert dev_id


def test_live_db_gauges(parent: TestClient, st: AppState, clock: FrozenClock) -> None:
    kid = add_kid(parent)
    dev_id, token = pair_device(parent, kid["id"], name="Mac 1", platform="macos")
    # Add a second device left in pairing state, plus a revoked device (must be excluded).
    r_pair = parent.post(f"/api/kids/{kid['id']}/devices", json={"name": "iPad 1", "platform": "ipados"})
    assert r_pair.status_code == 201
    revoked_id, _ = pair_device(parent, kid["id"], name="Old Mac", platform="macos")
    with session_scope(st.sessions) as db:
        now = st.clock.now()
        rev = db.get(Device, revoked_id)
        assert rev is not None
        rev.revoked_at = now
        # Open alert + closed alert (closed must be excluded).
        db.add(Alert(device_id=dev_id, kind="extension_missing", opened_at=now))
        db.add(Alert(device_id=dev_id, kind="quit", opened_at=now, closed_at=now))
        # Unexpired + expired LLM cache entries.
        db.add(
            LlmAnswer(
                kid_id=kid["id"],
                subject_key="web:https://example.com/1",
                instructions_hash="h1",
                decision="allow",
                created_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
        db.add(
            LlmAnswer(
                kid_id=kid["id"],
                subject_key="web:https://example.com/2",
                instructions_hash="h2",
                decision="allow",
                created_at=now - timedelta(hours=2),
                expires_at=now - timedelta(hours=1),
            )
        )

    # Create a pending access request, advance clock by 120s, and add an expired one.
    r_req = parent.post(
        "/api/device/v1/access-requests",
        headers=bearer(token),
        json={
            "id": "req-live-1",
            "subject": {"kind": "app", "bundle_id": "com.mojang.minecraft", "app_name": "Minecraft"},
        },
    )
    assert r_req.status_code == 201
    with session_scope(st.sessions) as db:
        req1 = db.scalar(select(AccessRequest).where(AccessRequest.id == "req-live-1"))
        assert req1 is not None
        db.add(
            AccessRequest(
                id="req-expired",
                kid_id=kid["id"],
                device_id=dev_id,
                subject_id=req1.subject_id,
                status="pending",
                created_at=START - timedelta(hours=2),
                expires_at=START - timedelta(minutes=1),
            )
        )
    clock.advance(seconds=120)

    parsed = _parse(st)
    assert _sample(parsed, "guardian_db_up") == 1.0
    assert (_sample(parsed, "guardian_db_size_bytes", file="main") or 0) > 0
    assert (_sample(parsed, "guardian_db_size_bytes", file="wal") or 0) >= 0
    assert _sample(parsed, "guardian_llm_configured") == 1.0
    assert _sample(parsed, "guardian_llm_inflight") == 0.0
    assert _sample(parsed, "guardian_llm_cache_entries") == 1.0
    assert _sample(parsed, "guardian_kids_total") == 1.0
    assert _sample(parsed, "guardian_devices", platform="macos", status="online") == 1.0
    assert _sample(parsed, "guardian_devices", platform="ipados", status="pairing") == 1.0
    assert _sample(parsed, "guardian_devices", platform="macos", status="revoked") is None
    assert _sample(parsed, "guardian_open_alerts", kind="extension_missing") == 1.0
    assert _sample(parsed, "guardian_open_alerts", kind="quit") is None
    assert _sample(parsed, "guardian_pending_access_requests") == 1.0
    assert _sample(parsed, "guardian_oldest_pending_request_seconds") == pytest.approx(120.0)
