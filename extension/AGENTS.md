# extension/

Owner: extension agent. Chrome MV3 extension. Contract: [extension protocol](../docs/extension-protocol.md); subject and canonical URL rules: [device protocol](../docs/device-protocol.md) > Subject.

## Stack

TypeScript (strict), esbuild, pnpm, Vitest, Playwright (Chromium with a temp persistent profile + `--load-extension`). Output: `dist/` (unpacked extension). Branded Chrome ignores `--load-extension`; tests use Playwright Chromium or Chrome for Testing.

## Rules

- Never talk to the server. Only to the Mac app on `ws://127.0.0.1:<port>/ext/v1` (`config.json`).
- `public/manifest.json` has a fixed `key`: extension ID `bmelmhjknkcpdfhhpjhdmdpbjmjogcag` (also in `docs/extension-protocol.md`). Never change `key`. The private key is not in git; see the protocol doc for its Keychain location.
- Canonical URL code passes every vector in `../contracts/url-canonicalization.json`. Message types are tested against `../contracts/extension/v1/`.
- Dev/test: a fake Mac app (small WebSocket server in tests) on port 47801. Build writes a dev `config.json` only into `dist/` for tests.
- The Mac app embeds `dist/` (via `make -C ../macos build`). Keep `make build` output deterministic.

## Commands (keep `Makefile` in sync)

| Target | Does |
|---|---|
| `make setup` | `pnpm install` |
| `make dev` | esbuild watch into `dist/` |
| `make test` | Vitest |
| `make e2e` | Playwright with a fake Mac app |
| `make lint` | `tsc --noEmit`, ESLint, Prettier check |
| `make build` | production `dist/` |
