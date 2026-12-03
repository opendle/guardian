# Full-stack e2e. Owner: integration. Skill: full-stack-e2e.

.PHONY: setup test lint fmt build run

setup:
	pnpm install
	pnpm exec playwright install chromium

# Docker image + dev Mac app + installed extension (about 6 min). E2E_LLM=1 adds real LLM calls.
run test:
	./run.sh

lint:
	pnpm exec tsc -p .

fmt build:
	@true
