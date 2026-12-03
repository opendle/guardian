# web tasks. Owner: web agent. The root Makefile calls: setup dev test lint fmt build.

.PHONY: setup dev test lint fmt build api-types e2e screenshots icons

setup:
	pnpm install --frozen-lockfile
	pnpm exec playwright install chromium

# Vite on :5173; proxies /api, /updates, /healthz to PC_API (default http://127.0.0.1:8787).
dev:
	pnpm exec vite

test:
	pnpm exec vitest run

lint:
	pnpm lint

fmt:
	pnpm fmt

build:
	pnpm build

api-types:
	pnpm api-types

# Builds, then runs Playwright against a real server (own data dir, demo seed) on :8799.
e2e: build
	pnpm exec playwright test --project=setup --project=e2e

# Every screen, phone + desktop, light + dark, to out/screenshots/.
screenshots: build
	pnpm exec playwright test --project=setup --project=screens

icons:
	node scripts/icons.mjs
