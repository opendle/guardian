"""App factory."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel

from .api import activity, icons, kids, live, messages, push, requests, rules
from .auth import routes as auth_routes
from .clock import Clock
from .config import Config
from .db import make_engine, make_sessionmaker, session_scope
from .device import routes as device_routes
from .errors import ErrorResponse, install_error_handlers
from .hub import Hub
from .llm.client import LlmClient
from .llm.service import DecisionClient, LlmService
from .migrate import upgrade
from .push.notify import PushPayload
from .push.sender import PushService, Transport
from .seed import seed
from .state import AppState
from .static import install_static
from .tasks import maintenance_loop

log = logging.getLogger("pcserver")

_DEFAULT = object()


class Health(BaseModel):
    ok: bool


def create_app(
    config: Config | None = None,
    clock: Clock | None = None,
    llm_client: DecisionClient | object | None = _DEFAULT,
    push_transport: Transport | None = None,
    background: bool = True,
) -> FastAPI:
    config = config or Config.from_env()
    clock = clock or Clock()
    config.data_dir.mkdir(parents=True, exist_ok=True)
    (config.data_dir / "updates").mkdir(exist_ok=True)
    upgrade(config.db_url)
    engine = make_engine(config.db_url)
    sessions = make_sessionmaker(engine)
    with session_scope(sessions) as db:
        created = seed(db, clock.now())
    if created:
        log.info("seeded groups: %s", ", ".join(created))

    if llm_client is _DEFAULT:
        llm_client = (
            LlmClient(
                config.llm_base_url, config.llm_api_key, config.llm_model, config.llm_reasoning_effort or None
            )
            if config.llm_configured
            else None
        )
    st = AppState(
        config=config,
        clock=clock,
        engine=engine,
        sessions=sessions,
        hub=Hub(),
        llm=LlmService(llm_client),  # type: ignore[arg-type]
        push=PushService(sessions, config.data_dir, config.public_url, clock, push_transport),
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        st.hub.bind(asyncio.get_running_loop())
        task = st.spawn(maintenance_loop(st)) if background else None
        try:
            yield
        finally:
            if task:
                task.cancel()
            for t in list(st.tasks):
                t.cancel()
            st.push.shutdown()

    app = FastAPI(
        title="Guardian",
        version="1.0.0",
        lifespan=lifespan,
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.pc = st
    install_error_handlers(app)

    @app.get("/healthz", response_model=Health, tags=["meta"])
    def healthz() -> Health:
        return Health(ok=True)

    for r in (
        device_routes.router,
        auth_routes.router,
        kids.router,
        rules.router,
        activity.router,
        requests.router,
        messages.router,
        live.router,
        push.router,
        icons.router,
    ):
        app.include_router(r)
    install_static(
        app, config.web_dist, config.data_dir / "updates", config.public_url, config.mac_appcast_url
    )
    app.openapi = lambda: build_openapi(app)  # type: ignore[method-assign]
    return app


EXTRA_SCHEMAS: list[type[BaseModel]] = [
    PushPayload,
    live.LiveDecisionEvent,
    live.LiveAlertEvent,
    live.LiveRequestEvent,
    live.LiveMessageEvent,
    ErrorResponse,
]


def build_openapi(app: FastAPI) -> dict[str, Any]:
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description="Parent API (`/api/*`, session cookie) and device API (`/api/device/v1/*`, bearer token).",
        routes=app.routes,
    )
    comps = schema.setdefault("components", {}).setdefault("schemas", {})
    for model in EXTRA_SCHEMAS:
        js = model.model_json_schema(ref_template="#/components/schemas/{model}")
        for name, sub in js.pop("$defs", {}).items():
            comps.setdefault(name, sub)
        comps[model.__name__] = js
    # Validation errors use ErrorResponse with status 400 (see errors.py).
    for path in schema.get("paths", {}).values():
        for op in path.values():
            resp = op.get("responses", {})
            if resp.pop("422", None) is not None:
                resp.setdefault(
                    "400",
                    {
                        "description": "Bad Request",
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}
                        },
                    },
                )
    for name in ("HTTPValidationError", "ValidationError"):
        comps.pop(name, None)
    app.openapi_schema = schema
    return schema
