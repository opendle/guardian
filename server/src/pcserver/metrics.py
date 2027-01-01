"""Internal Prometheus metrics, live DB collector and HTTP scrape server."""

from __future__ import annotations

import logging
import threading
import time
from collections import Counter as PyCounter
from collections.abc import Iterator
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.metrics_core import Metric
from prometheus_client.registry import Collector
from sqlalchemy import func, select, text
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .db import session_scope
from .device.alerts import device_state
from .models import AccessRequest, Alert, ChallengeResponse, Check, Device, Kid, LlmAnswer, PushSubscription
from .rules.service import get_settings

if TYPE_CHECKING:
    from .llm.client import LlmUsage
    from .state import AppState

log = logging.getLogger(__name__)

HTTP_DURATION_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
CHECK_DURATION_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
LLM_DURATION_BUCKETS = (0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 15.0, 30.0, 60.0)

CHECK_DECISIONS_24H = ("allow", "challenge", "block")
ACCESS_REQUEST_STATUSES_24H = ("pending", "approved", "denied", "expired")
CHALLENGE_CHOICES_24H = ("continue", "go_back")
LLM_DECISIONS_24H = ("allow", "allow_notify", "challenge", "block_ask", "block")

SSE_ROUTES = frozenset({"/api/live", "/api/device/v1/stream"})
KNOWN_DEVICE_EVENTS = frozenset(
    {
        "started",
        "stopping",
        "sleep",
        "wake",
        "extension_missing",
        "extension_ok",
        "unpair",
        "relocked",
        "unlocked",
    }
)


def _file_size(path: Path) -> float:
    try:
        return float(path.stat().st_size)
    except OSError:
        return 0.0


class _LiveCollector(Collector):
    """Computes live gauges from AppState and SQLite on each scrape."""

    def __init__(self, metrics: Metrics) -> None:
        self._metrics = metrics
        self._state: AppState | None = None

    def bind(self, state: AppState) -> None:
        self._state = state

    def describe(self) -> Iterator[Metric]:
        # Avoid querying SQLite during registry.register().
        return iter(())

    def collect(self) -> Iterator[Metric]:
        st = self._state
        if st is None:
            return

        db_size = GaugeMetricFamily(
            "guardian_db_size_bytes", "SQLite database file size in bytes.", labels=["file"]
        )
        db_size.add_metric(["main"], _file_size(st.config.data_dir / "app.db"))
        db_size.add_metric(["wal"], _file_size(st.config.data_dir / "app.db-wal"))
        yield db_size

        parents_conn, device_conn = st.hub.connection_counts()
        sse = GaugeMetricFamily(
            "guardian_sse_connections", "Active SSE connections by channel.", labels=["channel"]
        )
        sse.add_metric(["parents"], float(parents_conn))
        sse.add_metric(["device"], float(device_conn))
        yield sse

        llm_cfg = GaugeMetricFamily("guardian_llm_configured", "Whether an LLM client is configured.")
        llm_cfg.add_metric([], 1.0 if st.llm.configured else 0.0)
        yield llm_cfg

        llm_inf = GaugeMetricFamily("guardian_llm_inflight", "Number of in-flight LLM requests.")
        llm_inf.add_metric([], float(len(st.llm.inflight)))
        yield llm_inf

        db_up = GaugeMetricFamily("guardian_db_up", "Database connectivity (1 = up, 0 = down).")
        try:
            with st.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            with session_scope(st.sessions) as db:
                now = st.clock.now()
                cutoff = now - timedelta(hours=24)

                kids = db.scalars(select(Kid).order_by(Kid.name, Kid.id)).all()
                kid_names_by_id = {k.id: k.name for k in kids}
                all_kid_names = sorted(set(kid_names_by_id.values()))
                self._metrics.set_kid_names(kid_names_by_id)

                cache_rows = db.execute(
                    select(LlmAnswer.kid_id, func.count())
                    .where(LlmAnswer.expires_at > now)
                    .group_by(LlmAnswer.kid_id)
                ).all()
                cache_by_kid: PyCounter[str] = PyCounter({name: 0 for name in all_kid_names})
                for kid_id, count in cache_rows:
                    cache_by_kid[kid_names_by_id.get(kid_id, "unknown")] += int(count)

                active_push = (
                    db.scalar(
                        select(func.count())
                        .select_from(PushSubscription)
                        .where(PushSubscription.failure_count == 0)
                    )
                    or 0
                )
                failing_push = (
                    db.scalar(
                        select(func.count())
                        .select_from(PushSubscription)
                        .where(PushSubscription.failure_count > 0)
                    )
                    or 0
                )
                kids_count = len(kids)

                silent_after = get_settings(db).silent_after_minutes
                device_rows = db.scalars(select(Device).where(Device.revoked_at.is_(None))).all()
                device_counts: PyCounter[tuple[str, str, str]] = PyCounter()
                for d in device_rows:
                    status, _ = device_state(db, d, now, silent_after)
                    device_counts[(kid_names_by_id.get(d.kid_id, "unknown"), d.platform, status)] += 1

                alert_rows = db.execute(
                    select(Device.kid_id, Alert.kind, func.count())
                    .join(Device, Alert.device_id == Device.id)
                    .where(Alert.closed_at.is_(None))
                    .group_by(Device.kid_id, Alert.kind)
                ).all()
                alert_counts: PyCounter[tuple[str, str]] = PyCounter()
                for kid_id, kind, count in alert_rows:
                    alert_counts[(kid_names_by_id.get(kid_id, "unknown"), str(kind))] += int(count)

                pending_rows = db.execute(
                    select(AccessRequest.kid_id, AccessRequest.created_at)
                    .where(AccessRequest.status == "pending", AccessRequest.expires_at > now)
                    .order_by(AccessRequest.created_at.asc())
                ).all()
                pending_by_kid: PyCounter[str] = PyCounter({name: 0 for name in all_kid_names})
                for kid_id, _created_at in pending_rows:
                    pending_by_kid[kid_names_by_id.get(kid_id, "unknown")] += 1
                oldest_age = max(0.0, (now - pending_rows[0][1]).total_seconds()) if pending_rows else 0.0

                checks_24h: PyCounter[tuple[str, str]] = PyCounter(
                    {(name, dec): 0 for name in all_kid_names for dec in CHECK_DECISIONS_24H}
                )
                for kid_id, dec, count in db.execute(
                    select(Check.kid_id, Check.decision, func.count())
                    .where(Check.created_at >= cutoff)
                    .group_by(Check.kid_id, Check.decision)
                ).all():
                    checks_24h[(kid_names_by_id.get(kid_id, "unknown"), str(dec))] += int(count)

                requests_24h: PyCounter[tuple[str, str]] = PyCounter(
                    {(name, status): 0 for name in all_kid_names for status in ACCESS_REQUEST_STATUSES_24H}
                )
                for kid_id, status, count in db.execute(
                    select(AccessRequest.kid_id, AccessRequest.status, func.count())
                    .where(AccessRequest.created_at >= cutoff)
                    .group_by(AccessRequest.kid_id, AccessRequest.status)
                ).all():
                    requests_24h[(kid_names_by_id.get(kid_id, "unknown"), str(status))] += int(count)

                challenges_24h: PyCounter[tuple[str, str]] = PyCounter(
                    {(name, choice): 0 for name in all_kid_names for choice in CHALLENGE_CHOICES_24H}
                )
                for kid_id, choice, count in db.execute(
                    select(ChallengeResponse.kid_id, ChallengeResponse.choice, func.count())
                    .where(ChallengeResponse.at >= cutoff)
                    .group_by(ChallengeResponse.kid_id, ChallengeResponse.choice)
                ).all():
                    challenges_24h[(kid_names_by_id.get(kid_id, "unknown"), str(choice))] += int(count)

                llm_answers_24h: PyCounter[tuple[str, str]] = PyCounter(
                    {(name, dec): 0 for name in all_kid_names for dec in LLM_DECISIONS_24H}
                )
                for kid_id, dec, count in db.execute(
                    select(LlmAnswer.kid_id, LlmAnswer.decision, func.count())
                    .where(LlmAnswer.created_at >= cutoff)
                    .group_by(LlmAnswer.kid_id, LlmAnswer.decision)
                ).all():
                    llm_answers_24h[(kid_names_by_id.get(kid_id, "unknown"), str(dec))] += int(count)
        except Exception:
            log.warning("metrics DB scrape failed", exc_info=True)
            db_up.add_metric([], 0.0)
            yield db_up
            return

        db_up.add_metric([], 1.0)
        yield db_up

        kid_info_g = GaugeMetricFamily(
            "guardian_kid_info", "Configured kids (constant 1 per kid).", labels=["kid"]
        )
        for name in all_kid_names:
            kid_info_g.add_metric([name], 1.0)
        yield kid_info_g

        cache_g = GaugeMetricFamily(
            "guardian_llm_cache_entries", "Active unexpired LLM cache entries by kid.", labels=["kid"]
        )
        for name, count in sorted(cache_by_kid.items()):
            cache_g.add_metric([name], float(count))
        yield cache_g

        push_g = GaugeMetricFamily(
            "guardian_push_subscriptions", "Push subscriptions by state.", labels=["state"]
        )
        push_g.add_metric(["active"], float(active_push))
        push_g.add_metric(["failing"], float(failing_push))
        yield push_g

        kids_g = GaugeMetricFamily("guardian_kids_total", "Total number of kids.")
        kids_g.add_metric([], float(kids_count))
        yield kids_g

        devices_g = GaugeMetricFamily(
            "guardian_devices",
            "Non-revoked devices by kid, platform and status.",
            labels=["kid", "platform", "status"],
        )
        for (name, platform, status), count in sorted(device_counts.items()):
            devices_g.add_metric([name, platform, status], float(count))
        yield devices_g

        alerts_g = GaugeMetricFamily(
            "guardian_open_alerts", "Open device alerts by kid and kind.", labels=["kid", "kind"]
        )
        for (name, kind), count in sorted(alert_counts.items()):
            alerts_g.add_metric([name, kind], float(count))
        yield alerts_g

        pending_g = GaugeMetricFamily(
            "guardian_pending_access_requests", "Active pending access requests by kid.", labels=["kid"]
        )
        for name, count in sorted(pending_by_kid.items()):
            pending_g.add_metric([name], float(count))
        yield pending_g

        oldest_g = GaugeMetricFamily(
            "guardian_oldest_pending_request_seconds", "Age in seconds of the oldest pending access request."
        )
        oldest_g.add_metric([], oldest_age)
        yield oldest_g

        checks_24h_g = GaugeMetricFamily(
            "guardian_checks_24h",
            "Logged access checks in the last 24 hours by kid and decision.",
            labels=["kid", "decision"],
        )
        for (name, dec), count in sorted(checks_24h.items()):
            checks_24h_g.add_metric([name, dec], float(count))
        yield checks_24h_g

        req_24h_g = GaugeMetricFamily(
            "guardian_access_requests_24h",
            "Access requests created in the last 24 hours by kid and status.",
            labels=["kid", "status"],
        )
        for (name, status), count in sorted(requests_24h.items()):
            req_24h_g.add_metric([name, status], float(count))
        yield req_24h_g

        chal_24h_g = GaugeMetricFamily(
            "guardian_challenge_responses_24h",
            "Challenge responses in the last 24 hours by kid and choice.",
            labels=["kid", "choice"],
        )
        for (name, choice), count in sorted(challenges_24h.items()):
            chal_24h_g.add_metric([name, choice], float(count))
        yield chal_24h_g

        llm_24h_g = GaugeMetricFamily(
            "guardian_llm_answers_24h",
            "LLM answers stored in the last 24 hours by kid and decision.",
            labels=["kid", "decision"],
        )
        for (name, dec), count in sorted(llm_answers_24h.items()):
            llm_24h_g.add_metric([name, dec], float(count))
        yield llm_24h_g


class Metrics:
    """Isolated Prometheus registry and counters/histograms for one app instance."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self._lock = threading.Lock()
        self._kid_names: dict[str, str] = {}
        self._state: AppState | None = None
        self._live = _LiveCollector(self)
        self.registry.register(self._live)

        self.process_start_time = Gauge(
            "guardian_process_start_time_seconds",
            "Process start time as Unix timestamp in seconds.",
            registry=self.registry,
        )
        self.process_start_time.set(time.time())

        self.http_requests = Counter(
            "guardian_http_requests",
            "Total HTTP requests.",
            ["method", "route", "status_class"],
            registry=self.registry,
        )
        self.http_request_duration = Histogram(
            "guardian_http_request_duration_seconds",
            "HTTP request duration in seconds.",
            ["route"],
            buckets=HTTP_DURATION_BUCKETS,
            registry=self.registry,
        )
        self.hub_dropped_events = Counter(
            "guardian_hub_dropped_events",
            "Total SSE hub events dropped because a subscriber queue was full.",
            ["channel"],
            registry=self.registry,
        )
        self.checks = Counter(
            "guardian_checks",
            "Total logged access checks.",
            ["kid", "decision", "source", "subject_kind"],
            registry=self.registry,
        )
        self.check_duration = Histogram(
            "guardian_check_duration_seconds",
            "Logged access check duration in seconds.",
            ["source"],
            buckets=CHECK_DURATION_BUCKETS,
            registry=self.registry,
        )
        self.check_llm_pending = Counter(
            "guardian_check_llm_pending",
            "Total access checks returned while LLM review remained pending.",
            ["kid"],
            registry=self.registry,
        )
        self.challenge_responses = Counter(
            "guardian_challenge_responses",
            "Total challenge responses by kid and choice.",
            ["kid", "choice"],
            registry=self.registry,
        )
        self.access_requests = Counter(
            "guardian_access_requests",
            "Total access request transitions by kid and status.",
            ["kid", "status"],
            registry=self.registry,
        )
        self.llm_requests = Counter(
            "guardian_llm_requests",
            "Total LLM requests by kid, operation and outcome.",
            ["kid", "operation", "outcome"],
            registry=self.registry,
        )
        self.llm_tokens = Counter(
            "guardian_llm_tokens",
            "Total LLM tokens consumed by kid, operation, model and token type.",
            ["kid", "operation", "model", "token_type"],
            registry=self.registry,
        )
        self.llm_request_duration = Histogram(
            "guardian_llm_request_duration_seconds",
            "LLM API call duration in seconds.",
            ["operation"],
            buckets=LLM_DURATION_BUCKETS,
            registry=self.registry,
        )
        self.push_deliveries = Counter(
            "guardian_push_deliveries",
            "Total Web Push delivery attempts by payload type and outcome.",
            ["type", "outcome"],
            registry=self.registry,
        )
        self.maintenance_last_tick = Gauge(
            "guardian_maintenance_last_tick_timestamp_seconds",
            "Unix timestamp of the last successful maintenance tick.",
            registry=self.registry,
        )
        self.maintenance_last_retention = Gauge(
            "guardian_maintenance_last_retention_timestamp_seconds",
            "Unix timestamp of the last successful retention run.",
            registry=self.registry,
        )
        self.maintenance_errors = Counter(
            "guardian_maintenance_errors",
            "Total maintenance loop errors by phase.",
            ["phase"],
            registry=self.registry,
        )
        self.device_heartbeats = Counter(
            "guardian_device_heartbeats",
            "Total device heartbeats received.",
            registry=self.registry,
        )
        self.device_usage_segments = Counter(
            "guardian_device_usage_segments",
            "Total device usage segments accepted.",
            registry=self.registry,
        )
        self.device_events = Counter(
            "guardian_device_events",
            "Total device events accepted by event type.",
            ["type"],
            registry=self.registry,
        )
        self.rate_limited = Counter(
            "guardian_rate_limited",
            "Total requests rejected by rate limiting.",
            ["endpoint"],
            registry=self.registry,
        )

        # Pre-initialize small bounded label sets so rate()/increase() see initial zero series.
        for channel in ("parents", "device"):
            self.hub_dropped_events.labels(channel)
        for phase in ("tick", "retention"):
            self.maintenance_errors.labels(phase)
        for endpoint in ("pair", "unlock"):
            self.rate_limited.labels(endpoint)

    def bind(self, state: AppState) -> None:
        self._state = state
        self._live.bind(state)

    def set_kid_names(self, names: dict[str, str]) -> None:
        with self._lock:
            self._kid_names = dict(names)

    def kid_name(self, kid_id: str | None) -> str:
        if not kid_id:
            return "unknown"
        with self._lock:
            cached = self._kid_names.get(kid_id)
        if cached is not None:
            return cached
        st = self._state
        if st is None:
            return "unknown"
        try:
            with session_scope(st.sessions) as db:
                names = {k.id: k.name for k in db.scalars(select(Kid)).all()}
        except Exception:
            return "unknown"
        with self._lock:
            self._kid_names = names
            return self._kid_names.get(kid_id, "unknown")

    def render(self) -> bytes:
        return generate_latest(self.registry)

    def record_http_request(self, method: str, route: str, status: int, duration: float | None) -> None:
        self.http_requests.labels(method, route, f"{status // 100}xx").inc()
        if duration is not None:
            self.http_request_duration.labels(route).observe(duration)

    def record_hub_drop(self, channel: str) -> None:
        self.hub_dropped_events.labels(channel).inc()

    def record_check(
        self, kid: str, decision: str, source: str, subject_kind: str, duration: float, llm_pending: bool
    ) -> None:
        k = kid or "unknown"
        self.checks.labels(k, decision, source, subject_kind).inc()
        self.check_duration.labels(source).observe(duration)
        if llm_pending:
            self.check_llm_pending.labels(k).inc()

    def record_challenge_response(self, kid: str, choice: str) -> None:
        self.challenge_responses.labels(kid or "unknown", choice).inc()

    def record_access_request(self, kid: str, status: str) -> None:
        self.access_requests.labels(kid or "unknown", status).inc()

    def record_llm_request(
        self, kid: str, operation: str, outcome: str, duration: float | None = None
    ) -> None:
        self.llm_requests.labels(kid or "unknown", operation, outcome).inc()
        if duration is not None:
            self.llm_request_duration.labels(operation).observe(duration)

    def record_llm_tokens(self, kid: str, operation: str, model: str, usage: LlmUsage) -> None:
        k = kid or "unknown"
        m = model or "unknown"
        for token_type, count in (
            ("input", usage.input_tokens),
            ("output", usage.output_tokens),
            ("cached_input", usage.cached_input_tokens),
            ("reasoning", usage.reasoning_tokens),
        ):
            if count > 0:
                self.llm_tokens.labels(k, operation, m, token_type).inc(count)

    def record_push_delivery(self, payload_type: str, outcome: str) -> None:
        self.push_deliveries.labels(payload_type, outcome).inc()

    def record_maintenance_tick(self) -> None:
        self.maintenance_last_tick.set(time.time())

    def record_maintenance_retention(self) -> None:
        self.maintenance_last_retention.set(time.time())

    def record_maintenance_error(self, phase: str) -> None:
        self.maintenance_errors.labels(phase).inc()

    def record_heartbeat(self) -> None:
        self.device_heartbeats.inc()

    def record_usage_segments(self, count: int) -> None:
        if count > 0:
            self.device_usage_segments.inc(count)

    def record_device_event(self, event_type: str) -> None:
        label = event_type if event_type in KNOWN_DEVICE_EVENTS else "other"
        self.device_events.labels(label).inc()

    def record_rate_limited(self, endpoint: str) -> None:
        self.rate_limited.labels(endpoint).inc()


def _route_label(scope: Scope) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    if not isinstance(path, str) or not path:
        return "/unmatched"
    if path == "/{path:path}":
        return "/static"
    return path


class MetricsMiddleware:
    """ASGI middleware that records HTTP request counts and non-SSE latency."""

    def __init__(self, app: ASGIApp, metrics: Metrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        t0 = time.monotonic()
        method = str(scope.get("method", "UNKNOWN"))
        status_code = 500
        response_started = False
        recorded_sse = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, response_started, recorded_sse
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                response_started = True
                route = _route_label(scope)
                if route in SSE_ROUTES:
                    self.metrics.record_http_request(method, route, status_code, duration=None)
                    recorded_sse = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except BaseException:
            if not recorded_sse:
                code = status_code if response_started else 500
                route = _route_label(scope)
                duration = None if route in SSE_ROUTES else (time.monotonic() - t0)
                self.metrics.record_http_request(method, route, code, duration=duration)
            raise
        else:
            if not recorded_sse:
                route = _route_label(scope)
                duration = None if route in SSE_ROUTES else (time.monotonic() - t0)
                self.metrics.record_http_request(method, route, status_code, duration=duration)


class _ReuseThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class MetricsServer:
    """Internal HTTP server exposing /metrics and /healthz on a daemon thread."""

    def __init__(self, metrics: Metrics, host: str, port: int) -> None:
        self.metrics = metrics
        self.host = host
        self.port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def bound_port(self) -> int:
        if self._httpd is None:
            return self.port
        return int(self._httpd.server_address[1])

    def start(self) -> None:
        metrics = self.metrics

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                if path == "/metrics":
                    body = metrics.render()
                    self.send_response(200)
                    self.send_header("Content-Type", CONTENT_TYPE_LATEST)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/healthz":
                    body = b"ok\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    body = b"not found\n"
                    self.send_response(404)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._httpd = _ReuseThreadingHTTPServer((self.host, self.port), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="metrics", daemon=True)
        self._thread.start()
        log.info("metrics server listening on %s:%s", self.host, self.bound_port)

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
