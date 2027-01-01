"""Internal Prometheus metrics, live DB collector and HTTP scrape server."""

from __future__ import annotations

import logging
import threading
import time
from collections import Counter as PyCounter
from collections.abc import Iterator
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
from .models import AccessRequest, Alert, Device, Kid, LlmAnswer, PushSubscription
from .rules.service import get_settings

if TYPE_CHECKING:
    from .state import AppState

log = logging.getLogger(__name__)

HTTP_DURATION_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
CHECK_DURATION_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
LLM_DURATION_BUCKETS = (0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 15.0, 30.0, 60.0)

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

    def __init__(self) -> None:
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
                cache_count = (
                    db.scalar(select(func.count()).select_from(LlmAnswer).where(LlmAnswer.expires_at > now))
                    or 0
                )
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
                kids_count = db.scalar(select(func.count()).select_from(Kid)) or 0

                silent_after = get_settings(db).silent_after_minutes
                device_rows = db.scalars(select(Device).where(Device.revoked_at.is_(None))).all()
                device_counts: PyCounter[tuple[str, str]] = PyCounter()
                for d in device_rows:
                    status, _ = device_state(db, d, now, silent_after)
                    device_counts[(d.platform, status)] += 1

                alert_rows = db.execute(
                    select(Alert.kind, func.count()).where(Alert.closed_at.is_(None)).group_by(Alert.kind)
                ).all()

                pending_times = list(
                    db.scalars(
                        select(AccessRequest.created_at)
                        .where(AccessRequest.status == "pending", AccessRequest.expires_at > now)
                        .order_by(AccessRequest.created_at.asc())
                    ).all()
                )
                pending_count = len(pending_times)
                oldest_age = max(0.0, (now - pending_times[0]).total_seconds()) if pending_times else 0.0
        except Exception:
            log.warning("metrics DB scrape failed", exc_info=True)
            db_up.add_metric([], 0.0)
            yield db_up
            return

        db_up.add_metric([], 1.0)
        yield db_up

        cache_g = GaugeMetricFamily("guardian_llm_cache_entries", "Active unexpired LLM cache entries.")
        cache_g.add_metric([], float(cache_count))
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
            "guardian_devices", "Non-revoked devices by platform and status.", labels=["platform", "status"]
        )
        for (platform, status), count in sorted(device_counts.items()):
            devices_g.add_metric([platform, status], float(count))
        yield devices_g

        alerts_g = GaugeMetricFamily("guardian_open_alerts", "Open device alerts by kind.", labels=["kind"])
        for kind, count in sorted(alert_rows):
            alerts_g.add_metric([str(kind)], float(count))
        yield alerts_g

        pending_g = GaugeMetricFamily("guardian_pending_access_requests", "Active pending access requests.")
        pending_g.add_metric([], float(pending_count))
        yield pending_g

        oldest_g = GaugeMetricFamily(
            "guardian_oldest_pending_request_seconds", "Age in seconds of the oldest pending access request."
        )
        oldest_g.add_metric([], oldest_age)
        yield oldest_g


class Metrics:
    """Isolated Prometheus registry and counters/histograms for one app instance."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self._live = _LiveCollector()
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
            ["decision", "source", "subject_kind"],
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
            registry=self.registry,
        )
        self.llm_requests = Counter(
            "guardian_llm_requests",
            "Total LLM requests by operation and outcome.",
            ["operation", "outcome"],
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
        self._live.bind(state)

    def render(self) -> bytes:
        return generate_latest(self.registry)

    def record_http_request(self, method: str, route: str, status: int, duration: float | None) -> None:
        self.http_requests.labels(method, route, f"{status // 100}xx").inc()
        if duration is not None:
            self.http_request_duration.labels(route).observe(duration)

    def record_hub_drop(self, channel: str) -> None:
        self.hub_dropped_events.labels(channel).inc()

    def record_check(
        self, decision: str, source: str, subject_kind: str, duration: float, llm_pending: bool
    ) -> None:
        self.checks.labels(decision, source, subject_kind).inc()
        self.check_duration.labels(source).observe(duration)
        if llm_pending:
            self.check_llm_pending.inc()

    def record_llm_request(self, operation: str, outcome: str, duration: float | None = None) -> None:
        self.llm_requests.labels(operation, outcome).inc()
        if duration is not None:
            self.llm_request_duration.labels(operation).observe(duration)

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
