# Extension protocol v1

Contract between the Chrome extension and the Mac app on the same Mac. The extension never talks to the server. Example messages: [`contracts/extension/v1/`](../contracts/extension/v1). Change procedure: `.claude/skills/api-contract-change`.

## Install and update

- The Mac app bundle contains the built extension at `Contents/Resources/ChromeExtension/`.
- The bundled `manifest.json` version is `<app MARKETING_VERSION>.<app build number>`, set at app build time. Each app release ships a new extension version.
- At launch, if the bundled `manifest.json` version differs from the installed one, the Mac app copies it to `~/Library/Application Support/<bundle_id>/ChromeExtension/` (write to a temp dir, then swap with rename). It then writes `config.json` into that folder.
- Two install modes:
  - **Chrome Web Store (kid Macs):** the extension is an unlisted [Chrome Web Store](https://chromewebstore.google.com/detail/guardian/pdpmlknfdjomcnfcjofgmcblfipjiado) item, `STORE_EXTENSION_ID = pdpmlknfdjomcnfcjofgmcblfipjiado`. The Chrome profile (`/api/chrome-policy.mobileconfig`) sets `ExtensionInstallForcelist` to `<STORE_EXTENSION_ID>;https://clients2.google.com/service/update2/crx`. Chrome installs it and keeps it updated. The kid cannot turn it off or remove it. Developer mode is not necessary (Family Link turns it off). Chrome on a Mac without MDM installs by policy only Web Store extensions. Parents can also install the store item directly without a Chrome profile (`installType` `normal`): it stays passive without blocking pages until a paired Guardian Mac app connects once. Each Mac release submits the bundled extension to the store (`extension/scripts/cws-publish.mjs`, [docs/chrome-web-store.md](chrome-web-store.md)). The store item has its own key, so its ID differs from the unpacked ID.
  - **Unpacked (dev/fallback):** the parent loads the Application Support folder once in Chrome (`chrome://extensions` > Developer mode > Load unpacked). Hold Option in the Mac app menu to reveal "Show Extension Folder".
- `manifest.json` has a fixed `key`, so the unpacked extension ID is stable: `EXTENSION_ID = bmelmhjknkcpdfhhpjhdmdpbjmjogcag`. The store zip has no `key`. The Mac app accepts only the origins `chrome-extension://<STORE_EXTENSION_ID>` and `chrome-extension://<EXTENSION_ID>`.
- The private key of `key` is not in git. It is in the parent Mac login Keychain, generic password, service `parental-control.extension-key`.
- Update: the Mac app sends `reload` (or `hello_ack.extension_version` is newer than the running version) → an unpacked extension calls `chrome.runtime.reload()`, which reloads the files from disk. A store extension calls `chrome.runtime.requestUpdateCheck()` and reloads on `onUpdateAvailable`. At most once per minute for the same target version (no loop if the new version is not available yet).

`config.json` (written by the Mac app, read by the extension with `fetch(chrome.runtime.getURL("config.json"))`):

```json
{"port": 47800, "token": "<random 32 bytes base64url>", "channel": "prod"}
```

Dev builds: port 47801, `channel: "dev"`.

A store extension (installed by policy or from the Chrome Web Store) has no `config.json` (the Mac app cannot write into Chrome's copy). It uses `{"port": 47800, "token": "", "channel": "prod"}`. The Mac app accepts the empty token. The `Origin` check (prod: only `STORE_EXTENSION_ID` and `EXTENSION_ID`) stays.

## Transport

- WebSocket `ws://127.0.0.1:<port>/ext/v1`. The Mac app listens on `127.0.0.1` only.
- The Mac app rejects the upgrade when `Origin` is not `chrome-extension://<STORE_EXTENSION_ID>` or `chrome-extension://<EXTENSION_ID>` (dev builds accept any `chrome-extension://` origin).
- The service worker opens the socket at start and on `chrome.alarms` (every 30 s) if closed. It sends `heartbeat` every 10 s; this traffic also keeps the MV3 service worker alive.
- Messages: JSON text frames `{"type": "...", ...}`. Requests carry `id` (string); the reply carries the same `id` as `reply_to`.
- First message must be `hello` with the right token (or `""`, see above), else the Mac app closes the socket (code 4401).
- The extension tracks tabs in `normal`, `popup` and `app` windows. `app` = installed web apps ("Install page as app", macOS bundle `com.google.Chrome.app.<id>`) and `--app` windows. `window_focused` is true when one of them has focus.
- Many Chrome profiles = many extension instances = many sockets. Each has an `instance_id` (UUID kept in `chrome.storage.local`).

## Extension → Mac app

| Type | Fields | Notes |
|---|---|---|
| `hello` | `id, token, protocol: 1, extension_version, instance_id, chrome_version` | first message |
| `heartbeat` | `window_focused: bool` | every 10 s |
| `state` | `window_focused: bool, tab: {tab_id, window_id, subject, media_playing: bool} \| null, media_tabs?: [{tab_id, window_id, subject}]` | on every change: tab activated, URL or metadata changed, window focus changed, media started/stopped. `tab` = active tab of the focused window, `null` if no Chrome window is focused or the active tab shows an extension page (block page). `media_playing` = the tab is audible or has a playing `<video>`/`<audio>`. `media_tabs` = other http(s) tabs (any window) that play media: audible and not muted, or a playing `<video>`/`<audio>` while the page is visible (`document.visibilityState`). Never the tab in `tab`; never a tab with an overlay or a block page (its media is paused). Omitted when empty. The Mac app records each subject key in `media_tabs` as one `background: true` segment. When Chrome is not frontmost, the Mac app treats `tab` with `media_playing: true` as a media tab too |
| `check` | `id, tab_id, subject` | request a decision; reply `decision` |
| `challenge_response` | `id, tab_id, check_id?, subject, choice: "continue"\|"go_back"` | reply `ack` |
| `access_request` | `id, tab_id, request_id, check_id?, subject, message?` | reply `access_request_ack`. `request_id`: UUID made once per "Ask a parent" submit, the same on each retry. The Mac app sends it as the device-protocol access request `id`. Absent (old extension): the Mac app makes one |

`subject` = web subject of the device protocol (canonical URL, `meta`). The extension canonicalizes URLs.

When to `check`: when the active tab of the focused window shows a new subject key (navigation, SPA navigation, tab switch, window focus). On YouTube, wait until `meta.channel_id` is known (max 2 s) before the check. Background tabs are checked when they become active. Media tabs are checked when they start to play media and when their subject key changes while they play (YouTube autoplay), and the extension applies their decisions (overlay and pause media, block page). No `check` for `about:blank` and extension pages. Without a decision after `hello_ack.timing.pending_ui_delay_ms`, the extension shows the pending state by itself.

## Mac app → extension

| Type | Fields | Notes |
|---|---|---|
| `hello_ack` | `reply_to, app_version, extension_version, paired: bool, timing: {pending_ui_delay_ms}` | `extension_version` = version the app ships |
| `decision` | `reply_to?, tab_id, subject_key, decision: "allow"\|"block"\|"challenge"\|"pending", reason?, source?, check_id?` | reply to `check`, or pushed when a decision changes (TTL re-check, `invalidate_cache`, grant). `pending` = show the pending state now |
| `ack` | `reply_to` | |
| `access_request_ack` | `reply_to, request_id, status, expires_at` | |
| `request_resolved` | `request_id, status, grant?` | |
| `recheck` | `subject_keys?: [..], all?: bool` | the extension sends `check` again for the active tab and the media tabs that match. The Mac app sends it at TTL expiry for the subject of `tab` and of each `media_tabs` entry |
| `reload` | `extension_version` | call `chrome.runtime.reload()` |
| `error` | `reply_to?, code, message` | |

The Mac app owns the decision cache, server calls, offline queue and usage segments. It builds web segments from `state` while Chrome is frontmost.

## Enforcement in Chrome

- `pending`: in-page overlay (closed shadow root, max z-index), dims the page, small spinner; pause all `<video>`/`<audio>`; block input.
- `challenge`: in-page modal over the paused page: the reason if any, a short line that parents will be told, buttons **Go back** (primary) and **Continue**. Choice → `challenge_response`, then `go_back` = `history.back()`, or close the tab if there is no history.
- `block`: redirect the tab to the extension page `blocked.html#<base64url JSON {url, subject_key, reason, check_id, mode, subject, replaced}>` (internal to the extension; `blocked.html` is web-accessible so the page can replace its own history entry). The page shows the reason and **Ask a parent** (optional message) and **Go back**. After `request_resolved` approved, it goes to the original URL.
- `allow`: remove any overlay.
- Overlays are re-added if page scripts remove them (MutationObserver).
- Pages where scripts cannot run (`chrome://`, Chrome Web Store): `block` uses the redirect; `challenge` uses the redirect to `blocked.html` with a challenge layout.

## Failure rules

- Mac app unreachable for 15 s (socket closed and reconnect fails): every http(s) tab shows a block overlay "Guardian is not running" until the socket is back. No server call.
- Extension gone or disabled: the Mac app sees no `state`/`heartbeat` with `window_focused: true` while Chrome is frontmost for `extension_missing_seconds` → native overlay over Chrome, `extension_missing` event to the server. The overlay has one button that opens `chrome://extensions` and hides the overlay for 60 s.

## Changes

- 2026-12-03: v1 first version.
- 2026-12-03: `access_request.request_id` (stable on retries); `state.media_tabs` (background media) (extension and mac must act).
- 2026-12-03: precise `media_tabs` rules; `recheck` also at TTL expiry of media tabs; `app` windows tracked like normal windows (mac: send `recheck` for media tab keys, treat `com.google.Chrome.app.*` as Chrome).
- 2026-12-03: set `EXTENSION_ID` (mac: accept this origin).
- 2026-12-03: clarify `state.tab = null` on extension pages, no `check` for `about:blank`, local pending delay, reload guard (mac: none).
- 2026-12-03: policy install: empty `hello.token` accepted, update through `requestUpdateCheck` (mac: accept `""`; done).
- 2026-12-03: Chrome Web Store item `STORE_EXTENSION_ID` replaces the self-hosted `.crx` (Chrome refuses off-store policy installs without MDM). The Mac app accepts both IDs (done).
- 2026-12-05: `decision` adds optional `request_id` and `request_expires_at` for AI `block_ask` auto-requests; `pending` and LLM `allow` notices render as small non-blocking corner pills (extension and mac updated).
