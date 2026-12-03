# server/

Owner: server agent. Also owns `deploy/`. Contracts to implement: [device protocol](../docs/device-protocol.md), [data model](../docs/data-model.md), rules engine and LLM in [architecture](../docs/architecture.md).

## Layout (target)

- `pyproject.toml` (project `pc-server`, Python 3.13, uv), `uv.lock`, `alembic.ini`, `migrations/`.
- `src/pcserver/`: app factory, `device/` (device API), `api/` (parent API), `rules/`, `llm/`, `push/`, `auth/` (passkeys, sessions), `cli.py` (`pc-admin`).
- `tests/`: pytest. Contract tests load every file in `../contracts/device/v1/`.
- `openapi.json`: committed export of the parent + device API. Re-export after each API change (`make openapi`); the web agent builds against it.

## Commands (keep `Makefile` in sync)

| Target | Does |
|---|---|
| `make setup` | `uv sync` |
| `make dev` | migrations + uvicorn reload on :8787, `DATA_DIR=.data`, reads `../.env` |
| `make test` | `uv run pytest` (no live LLM) |
| `make test-llm` | live LLM tests (`-m llm`) |
| `make lint` | `uv run ruff check`, `uv run ruff format --check`, `uv run pyright` |
| `make fmt` | `uv run ruff format`, `uv run ruff check --fix` |
| `make openapi` | write `openapi.json` without a running server |

Admin: `uv run pc-admin invite --name "Name"` prints a magic link.

## Rules

- Tests never call the real LLM by default. Mark live tests `@pytest.mark.llm`; they run only with `make test-llm` and a key in `../.env`.
- Every schema change has an Alembic migration. Never edit a committed migration.
- Seed data (architecture > Seed data) is idempotent, keyed by `seed_key`.
- Time: inject a clock; never call `datetime.now()` in rules code.
