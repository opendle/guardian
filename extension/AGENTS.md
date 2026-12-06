# extension/

Owner: extension agent. Chrome MV3 extension. Contract: [extension protocol](../docs/extension-protocol.md); subject and canonical URL rules: [device protocol](../docs/device-protocol.md) > Subject.

## Stack

TypeScript (strict), esbuild, pnpm, Vitest (+ happy-dom), Playwright (Chromium with a temp persistent profile + `--load-extension`), ESLint, Prettier. TypeScript stays on 6.x: typescript-eslint does not support 7.x yet.

## Layout

| Path                                  | What                                                                                             |
| ------------------------------------- | ------------------------------------------------------------------------------------------------ |
| `public/`                             | `manifest.json` (fixed `key`), `blocked.html`, icons. Copied as is into `dist/`.                 |
| `src/background/core.ts`              | Tab tracking and enforcement state machine. No `chrome.*`: unit tests drive it.                  |
| `src/background/transport.ts`         | Shared transport interface for WebSocket (Chrome) and native messaging (Safari).                 |
| `src/background/connection.ts`        | WebSocket to the Mac app: hello, heartbeat (10 s), reconnect backoff, request/reply.             |
| `src/background/native-connection.ts` | Safari native bridge: `sendNativeMessage` request/reply + long-poll push loop.                   |
| `src/background/runtime.ts`           | Shared MV3 background runtime: browser events, fail-closed timer, open-tab injection.            |
| `src/background/index.ts`             | Chrome service worker entry: WebSocket transport, install mode, update reload.                   |
| `src/background/index-safari.ts`      | Safari MV3 background entry (iPadOS 17+): native bridge and Safari-safe listeners.               |
| `src/content/index.ts`                | Content script (all frames). Top frame: metadata, media state, overlay. Sub frames: pause media. |
| `src/content/extract.ts`              | Pure metadata extractors (generic, OpenGraph, YouTube).                                          |
| `src/content/youtube-main.ts`         | YouTube main-world script: fresh player and channel data after SPA navigation.                   |
| `src/content/overlay.ts`              | Pending, challenge and offline overlay (closed shadow root, top layer, re-attach).               |
| `src/pages/blocked.ts`                | Block page (`blocked.html#<base64url JSON>`): "Ask a parent", live status, challenge fallback.   |
| `src/ui/theme.ts`                     | Shared tokens and components (light/dark) for overlay and block page.                            |
| `test/unit/`                          | Canonical URL vectors, extractors on `test/fixtures/*.html`, state machine, contract shapes.     |
| `test/e2e/`                           | Playwright with a fake Mac app (`harness.ts`).                                                   |

## Rules

- Never talk to the server. Only to the Mac app on `ws://127.0.0.1:<port>/ext/v1` (`config.json`).
- `public/manifest.json` has a fixed `key`: extension ID `bmelmhjknkcpdfhhpjhdmdpbjmjogcag` (also in `docs/extension-protocol.md`). Never change `key`. The private key is not in git; see the protocol doc for its Keychain location.
- Canonical URL code passes every vector in `../contracts/url-canonicalization.json`. Messages are tested against `../contracts/extension/v1/`.
- `dist/` never contains `config.json`. The Mac app writes it into the installed copy. E2E copies `dist/` to a temp dir and writes a test `config.json` there (random port and token, never 47800/47801: a dev Mac app may use them).
- The Mac app embeds `dist/` (stable path `extension/dist/`, via `make -C ../macos build`). `make build` output is deterministic (no source maps, no timestamps).
- Do not bump `version` in `public/manifest.json` (it stays `1.0.0`; unit and e2e tests use it). The Mac app build sets the bundled version to `<MARKETING_VERSION>.<build number>` (`macos/scripts/embed-extension.sh`). Each app release thus ships a new extension version: the Mac app copies the new files and the extension reloads itself (`hello_ack.extension_version` newer, or `reload`).
- E2E turns on developer mode in the temp profile (`chrome://extensions`): without it, `chrome.runtime.reload()` disables an unpacked extension. Kid Macs with the unpacked install need developer mode on for the same reason. The Chrome Web Store install (forced by the Chrome profile policy, `installType` `admin`) does not: it has no `config.json` (prod port, empty token) and updates through `requestUpdateCheck`.
- Chrome Web Store: `store.json` (publisher and item IDs), `scripts/store-zip.mjs`, `scripts/store-assets.mjs` (store icon, promo tile), `scripts/cws-publish.mjs` (API v2, service account; `--status` prints the item state and public key). `macos/scripts/release.sh` submits each release. Setup: [docs/chrome-web-store.md](../docs/chrome-web-store.md).
- Two IDs: the store item `pdpmlknfdjomcnfcjofgmcblfipjiado` (kid Macs) and the unpacked ID from `key` (dev, e2e). The store zip has no `key`.
- Enforcement covers the active tab of the focused window and media tabs (any window: audible and not muted, or a playing `<video>`/`<audio>` in a visible page). Windows tracked: `normal`, `popup`, `app` (installed web apps). Headless Chromium keeps every page visible and never audible: test hidden or muted cases in unit tests; e2e uses a second window for background media and `appWindowPath` for an app window.
- Access requests carry a client `request_id` (UUID). The block page reuses it on retry until a send succeeds.
- Kid-facing UI: change it only with a screenshot review (`make screenshots`, skill `extension-ui-review`).
- YouTube fixtures are trimmed real pages. To refresh: fetch the page, keep head tags, the microformat block and `ytInitialPlayerResponse`/`ytInitialData` (only `videoDetails`, `microformat`, `metadata`).

## Commands (keep `Makefile` in sync)

| Target              | Does                                                                                                                                                       |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `make setup`        | `pnpm install`                                                                                                                                             |
| `make dev`          | esbuild watch into `dist/` (inline source maps)                                                                                                            |
| `make build`        | production Chrome `dist/`                                                                                                                                  |
| `make build-safari` | production Safari `dist-safari/` (iPadOS 17+)                                                                                                              |
| `make test`         | Vitest                                                                                                                                                     |
| `make e2e`          | build, then Playwright with a fake Mac app (about 45 s)                                                                                                    |
| `make screenshots`  | overlay and block page, light and dark, into `out/screenshots/`                                                                                            |
| `make lint`         | `tsc --noEmit`, ESLint, Prettier check                                                                                                                     |
| `make fmt`          | Prettier write, ESLint fix                                                                                                                                 |
| `make package`      | deterministic zip of `dist/` into `out/`                                                                                                                   |
| `make store`        | Chrome Web Store zip (no `key`, `STORE_VERSION`), store icon, promo tile and 1280×800 screenshots in `out/store/` ([listing](../docs/chrome-web-store.md)) |
| `make icons`        | render `public/icons/*.png`                                                                                                                                |
| `make e2e-live`     | real YouTube (network): SPA metadata, challenge over the player                                                                                            |

Manual test in a real browser: `pnpm exec playwright` Chromium or Chrome for Testing with `--user-data-dir=<temp dir>` and `--load-extension=<copy of dist with config.json>`. Never load it into the developer's own Chrome profile.
