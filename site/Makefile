# site tasks. Owner: site agent. Keep these target names: the root Makefile calls them.

.PHONY: setup dev test lint fmt build screenshots deploy

setup:
	@command -v hugo >/dev/null || brew install hugo

# Live preview on :1313 (guide pages come from ../docs).
dev:
	hugo server --port 1313 --bind 127.0.0.1

build:
	hugo --minify --panicOnWarning --destination public

# Builds the image, starts it, checks routes, links, headers and agent Markdown.
test:
	scripts/check.sh

lint:
	hugo --panicOnWarning --renderToMemory --quiet
	@if command -v shellcheck >/dev/null; then shellcheck scripts/*.sh; else echo "shellcheck missing: brew install shellcheck"; fi

fmt:

# Capture the web app and the extension (demo data), then convert. NO_CAPTURE=1 converts existing PNGs only.
screenshots:
	scripts/showcase.sh $(if $(NO_CAPTURE),--no-capture)

deploy:
	scripts/deploy.sh
