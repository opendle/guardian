# extension tasks. The root Makefile calls setup, dev, test, lint, fmt, build.
# Output: dist/ (unpacked extension, stable path: the Mac app bundles it).

.PHONY: setup dev test e2e lint fmt build build-safari package store icons clean screenshots e2e-live

VERSION := $(shell node -p "require('./public/manifest.json').version")

setup:
	pnpm install --frozen-lockfile

dev:
	pnpm run dev

test:
	pnpm exec vitest run

e2e: build
	pnpm exec playwright test

lint:
	pnpm exec tsc --noEmit
	pnpm exec eslint .
	pnpm exec prettier --check .

fmt:
	pnpm exec prettier --write .
	pnpm exec eslint --fix .

build:
	node scripts/build.mjs

build-safari:
	node scripts/build.mjs --target=safari

# Zip of dist/ with fixed timestamps (same input, same bytes).
# Chrome Web Store upload: zip without "key", version STORE_VERSION; 1280×800 screenshots from `make screenshots`.
store: build
	@test -n "$(STORE_VERSION)" || { echo "set STORE_VERSION (higher than the last upload)"; exit 1; }
	node scripts/store-zip.mjs $(STORE_VERSION)
	node scripts/store-assets.mjs
	for s in block challenge block-waiting; do \
	  test -f out/screenshots/$$s-light.png || continue; \
	  sips --resampleHeight 800 out/screenshots/$$s-light.png --out out/store/$$s.png >/dev/null; \
	  sips --padToHeightWidth 800 1280 --padColor F2F4F3 out/store/$$s.png >/dev/null; \
	done

package: build
	mkdir -p out
	rm -f out/parental-control-extension-$(VERSION).zip
	cd dist && find . -exec touch -h -t 202001010000 {} + && find . -type f | LC_ALL=C sort | zip -X -q ../out/parental-control-extension-$(VERSION).zip -@
	@echo out/parental-control-extension-$(VERSION).zip

icons:
	node scripts/icons.mjs

clean:
	rm -rf dist dist-safari out test-results playwright-report .e2e

# Design review screenshots (light and dark) into out/screenshots/.
screenshots: build
	SCREENSHOTS=1 pnpm exec playwright test screenshots

# Real YouTube (needs network). Run when YouTube changes its pages.
e2e-live: build
	LIVE=1 pnpm exec playwright test live-youtube
