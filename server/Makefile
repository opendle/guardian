# server tasks. Owner: server agent. The root Makefile calls: setup dev test lint fmt build.

.PHONY: setup dev test test-llm lint fmt build openapi demo invite

export DATA_DIR ?= $(CURDIR)/.data
export PC_DEV ?= 1

setup:
	uv sync

# Migrations + seed run at app start. Reads ../.env (LLM_*). PUBLIC_URL = Vite origin.
dev:
	PUBLIC_URL=$${PUBLIC_URL:-http://localhost:5173} uv run uvicorn pcserver.main:factory --factory --reload \
		--reload-dir src --host 127.0.0.1 --port 8787 --proxy-headers --forwarded-allow-ips '*'

test:
	uv run pytest

# Live LLM tests: real calls with the key in ../.env.
test-llm:
	uv run pytest -m live -s

lint:
	uv run ruff check
	uv run ruff format --check
	uv run pyright

fmt:
	uv run ruff format
	uv run ruff check --fix

build:
	uv sync --frozen
	uv run python -c "import pcserver.app"

openapi:
	PC_NO_DOTENV=1 uv run python -m pcserver.export_openapi openapi.json

# Dev data: demo kids and a week of activity in .data (delete .data to start over).
demo:
	uv run pc-admin demo-seed

invite:
	PUBLIC_URL=$${PUBLIC_URL:-http://localhost:5173} uv run pc-admin invite --name "$${NAME:-Parent}"
