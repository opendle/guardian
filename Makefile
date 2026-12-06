# Root tasks. Each target delegates to the component Makefiles.
# Do not put component logic here: edit <component>/Makefile instead.

COMPONENTS := server web extension macos ipados site
.DEFAULT_GOAL := help

.PHONY: help setup dev server-dev web-dev test lint fmt build docker docker-up docker-down openapi check-secrets e2e-stack \
	$(foreach c,$(COMPONENTS),$(c)-setup $(c)-test $(c)-lint $(c)-build)

help:
	@echo "make setup          install hooks and all component deps"
	@echo "make dev            server :8787 + web :5173"
	@echo "make test|lint|fmt|build   run on all components"
	@echo "make <component>-<target>  one component (server, web, extension, macos, ipados, site)"
	@echo "make openapi        export server/openapi.json, regenerate web types"
	@echo "make docker         build the Docker image"
	@echo "make docker-up|docker-down   run the image with deploy/docker-compose.yml"
	@echo "make e2e-stack      full stack e2e (E2E_LLM=1 for real LLM calls)"

setup:
	git config core.hooksPath .githooks
	@for c in $(COMPONENTS); do $(MAKE) -C $$c setup || exit 1; done

dev:
	$(MAKE) -j2 server-dev web-dev

server-dev:
	$(MAKE) -C server dev
web-dev:
	$(MAKE) -C web dev

test lint fmt build:
	@for c in $(COMPONENTS); do $(MAKE) -C $$c $@ || exit 1; done

$(foreach c,$(COMPONENTS),$(c)-setup $(c)-test $(c)-lint $(c)-build):
	$(MAKE) -C $(firstword $(subst -, ,$@)) $(lastword $(subst -, ,$@))

openapi:
	$(MAKE) -C server openapi
	$(MAKE) -C web api-types

docker:
	docker build -f deploy/Dockerfile -t guardian:dev .

docker-up:
	docker compose -f deploy/docker-compose.yml up --build -d

docker-down:
	docker compose -f deploy/docker-compose.yml down

e2e-stack:
	$(MAKE) -C e2e run

check-secrets:
	.githooks/pre-commit --all
