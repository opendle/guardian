# server/

Owner: server agent. Also owns `deploy/`. Contracts to implement: [device protocol](../docs/device-protocol.md), [data model](../docs/data-model.md), rules engine and LLM in [architecture](../docs/architecture.md).

## Layout

- `pyproject.toml` (project `pc-server`, Python 3.13, uv), `uv.lock`, `alembic.ini`, `migrations/versions/`.
- `src/pcserver/`
  - `app.py` (factory, OpenAPI), `main.py` (`pc-server`), `cli.py` (`pc-admin`), `config.py` (env), `clock.py` (injected clock), `models.py`, `db.py`, `migrate.py`, `seed.py`, `demo.py`, `tasks.py` (maintenance loop), `hub.py` (in-process SSE pub/sub), `enrich.py` (page details for a pasted URL in `/api/kids/{id}/preview`: YouTube title, channel ID and name, length; other pages: title, description; tests never fetch: `no_page_fetch` fixture), `static.py` (SPA, `/updates`, `/updates/macos/appcast.xml` (local file, else proxied `MAC_APPCAST_URL`), `/updates/macos/latest.zip` redirect to the newest appcast zip, `/install.sh`; tests never fetch: monkeypatch `fetch_upstream`). Public without sign-in: `/updates`, `/install.sh`, `/api/chrome-policy.mobileconfig`.
  - `rules/`: `engine.py` (pure engine, no DB, no clock), `timeutil.py` (schedules, periods, DST), `matching.py`, `service.py` (DB → engine, usage), `check.py` (one `/check`: engine + LLM + decision log).
  - `llm/`: `prompt.py` (system prompt, `PROMPT_VERSION` is part of the cache key), `context.py` (input JSON, today summary), `client.py`, `service.py` (cache, shared calls, wait budget, late answer → `invalidate_cache`).
  - `device/`: device protocol routes, `alerts.py` (lifecycle → alerts, device status).
  - `api/`: parent API (`kids`, `rules`, `activity`, `requests`, `live`, `push`). `auth/`: passkeys, sessions, invites. `push/`: VAPID, delivery, payloads.
- `tests/`: pytest. `test_contracts.py` runs every file of `../contracts/device/v1/` (a new contract file fails the coverage test until you add it). `test_rules_engine.py` is the table of engine cases.
- `openapi.json`: export of the parent + device API. `test_openapi_is_current` fails when it is stale: run `make openapi`.

## Commands (keep `Makefile` in sync)

| Target | Does |
|---|---|
| `make setup` | `uv sync` |
| `make dev` | uvicorn reload on :8787, `DATA_DIR=.data`, `PUBLIC_URL=http://localhost:5173`, reads `../.env` |
| `make test` | `uv run pytest` (no live LLM) |
| `make test-llm` | live prompt tests (`pytest -m live`), real calls with `LLM_*` from `../.env` |
| `make lint` | ruff check, ruff format check, pyright |
| `make fmt` | ruff format, ruff check --fix |
| `make openapi` | write `openapi.json` without a running server |
| `make demo` | dev data: 2 kids, a week of activity, in `.data` |
| `make invite NAME=Vincent` | print a magic link for the dev server |

Start fresh in dev: stop the server, delete `server/.data/`.

Admin (`pc-admin`, also in the container: `docker compose exec guardian pc-admin …`): `invite --name`, `adults`, `revoke <adult>`, `logout <adult>`, `kids`, `devices`, `revoke-device <id>`, `seed`, `vapid-key`, `demo-seed` (needs `PC_DEV=1` or `--yes`).

## Config

Env: `PUBLIC_URL`, `DATA_DIR`, `PORT`, `METRICS_HOST` (default `127.0.0.1`), `METRICS_PORT` (default `9108`, `0` disables the internal `/metrics` server), `WEB_DIST`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_REASONING_EFFORT` (optional, for reasoning models), `TZ` (first-start default of `settings.timezone`), `LOG_LEVEL`, `MAC_APPCAST_URL` (Mac app feed when `$DATA_DIR/updates/macos/appcast.xml` is missing; default: latest GitHub release; empty: local only). `PC_NO_DOTENV=1` skips `../.env`.

## Rules

- Tests never call the real LLM by default. Live tests: `pytestmark = pytest.mark.live`; keep them few (each run costs calls).
- After a prompt change: bump `PROMPT_VERSION`, run `make test-llm`.
- Every schema change has an Alembic migration (skill `db-migration`). Never edit a committed migration.
- Seed data is idempotent, keyed by `seed_key`: each seeded group is created once, recorded in `settings.seeded_keys`, and never recreated after deletion (except `pc-admin seed`).
- Time: inject the clock (`AppState.clock`); never call `datetime.now()` in rules code.
- Get-or-create (client IDs, subject keys, unique values): use `db.insert_ignore` (INSERT … ON CONFLICT DO NOTHING), then read. Never check-then-insert: parallel device requests race.
- Push sends write to the DB: send after the commit, never inside an open write transaction.
- Async and streaming routes must not hold a DB session: use `detached_device`/`detached_adult` and `session_scope` in `run_in_threadpool`.

## Push payload (server → web service worker)

JSON `PushPayload` in `openapi.json` components: `{type, title, body, url, tag, kid_id?, request_id?, device_id?, actions?}`. `type`: `access_request` (url `/requests/{id}`), `challenge_continue` (url `/kids/{kid_id}`), `llm_notice` (url `/kids/{kid_id}`), `device_alert` (url `/devices/{device_id}`), `test` (url `/`). Actions (not on iOS): `approve:<minutes>` → `POST /api/requests/{request_id}/approve {minutes}`, `deny` → `POST /api/requests/{request_id}/deny`.

## Live stream (`GET /api/live`, SSE)

`snapshot` (LiveSnapshot) at connect; `activity` (KidLive, debounced 1 s) when a kid's state changes; `decision`, `alert`, `request` (LiveDecisionEvent, LiveAlertEvent, LiveRequestEvent) for toasts; `: ping` every 25 s. `GET /api/live/snapshot` returns the same snapshot as JSON.
