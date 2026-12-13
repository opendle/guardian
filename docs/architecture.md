# Architecture

Product requirements: [spec.md](spec.md). Contracts: [device-protocol.md](device-protocol.md), [extension-protocol.md](extension-protocol.md), [data-model.md](data-model.md). Example payloads: [`contracts/`](../contracts).

## System

```
 Parent phone/PC            Home server (Docker)               Kid Mac
 ┌──────────────┐  HTTPS  ┌───────────────────────────┐ HTTPS ┌─────────────────────────┐
 │ PWA (web/)   │◀───────▶│ reverse proxy (parent)    │◀─────▶│ Mac app (macos/)        │
 │ passkeys     │ /api    │  └▶ server/ :8787         │ /api/ │  menu-bar agent         │
 │ web push     │ SSE     │     FastAPI, SQLite /data │ device│  LaunchAgent, KeepAlive │
 └──────────────┘         │     serves web/dist       │ /v1   │  ws 127.0.0.1:47800     │
                          │     /updates (Sparkle)    │ SSE   │          ▲              │
                          │     ──▶ LLM endpoint      │       │  Chrome extension       │
                          └───────────────────────────┘       │  (extension/)           │
                                                              └─────────────────────────┘
```

- The server owns all decisions, rules, history and notifications. Clients do not know rules.
- The Mac app is the only paired device identity. The extension talks only to the Mac app.
- One Docker image, one process, one SQLite file. No external services except the LLM endpoint.

## Components

| Dir | Stack | Owner agent |
|---|---|---|
| `server/` | Python 3.13, uv, FastAPI, SQLAlchemy 2, Alembic, SQLite, py_webauthn, pywebpush, `openai` SDK, ruff, pyright, pytest | server |
| `deploy/` | Dockerfile, docker-compose, `.env.example` | server |
| `web/` | React, Vite, TypeScript, PWA (manifest + service worker), `openapi-typescript`, Vitest, Playwright, pnpm | web |
| `macos/` | Swift 6, SwiftUI, XcodeGen (`project.yml`), Sparkle 2, Network.framework | mac |
| `ipados/` | Swift 6, SwiftUI, XcodeGen (`project.yml`), Safari Web Extension, shares `macos/PCKit` | ipados |
| `extension/` | Chrome MV3 + Safari MV3 (`dist-safari/`), TypeScript, esbuild, Vitest, Playwright (Chromium), pnpm | extension |
| `docs/`, `contracts/` | Shared contracts | all (see AGENTS.md) |

`web/` and `extension/` have separate lockfiles on purpose (no root pnpm workspace): parallel agents never edit the same lockfile.

## Server

- Package `pcserver` in `server/src/pcserver/`, project name `pc-server`. Console scripts: `pc-server` (run migrations, then serve on `PORT`, default 8787) and `pc-admin` (admin CLI).
- `pc-admin invite --name "Vincent"` prints a one-time magic link `{PUBLIC_URL}/invite/<token>` (24 h). The link opens passkey registration and creates the adult.
- Routes:
  - `/api/device/v1/*`: device protocol (bearer device token).
  - `/api/*`: parent API (session cookie). OpenAPI at `/api/openapi.json`. Snapshot committed at `server/openapi.json` (`make -C server openapi`). `web/` generates its types from that file.
  - `/api/live`: parent SSE stream for the real-time page (events `snapshot`, `activity`, `decision`, `alert`, `request`; payloads in `server/openapi.json` components).
  - `/updates/*`: static files from `$DATA_DIR/updates/` (Sparkle appcast and zips). No auth.
  - `/healthz`: liveness.
  - Everything else: `web/dist` (`WEB_DIST`), SPA fallback to `index.html`.
- `$DATA_DIR` (`/data` in Docker, `server/.data/` in dev): `app.db`, `vapid_private.pem`, `vapid_public.txt` (auto-generated on first start), `updates/macos/`.
- Config (env): `PUBLIC_URL`, `DATA_DIR`, `PORT`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `TZ`, `LOG_LEVEL`. In dev the server also reads the repo-root `.env`.
- Auth: passkeys only (py_webauthn). RP ID = host of `PUBLIC_URL`; origin = `PUBLIC_URL`. Session cookie `pc_session` (HttpOnly, SameSite=Lax, Secure when `PUBLIC_URL` is https), 90 days, sliding. In dev `PUBLIC_URL=http://localhost:5173` (WebAuthn accepts http on localhost; Vite proxies `/api` so the origin matches).
- Web Push: VAPID keys in `$DATA_DIR`, `sub` = `PUBLIC_URL`. Delete subscriptions on 404/410. Notification payload: `PushPayload` in `server/openapi.json` (`{type, title, body, url, tag, kid_id?, request_id?, device_id?, actions?}`); tap opens `url` in the PWA. Actions `approve:<minutes>` and `deny` call the request endpoints. iOS has no action buttons: approve/deny happens on the opened page.
- Behind the reverse proxy: trust `X-Forwarded-For/Proto`. SSE responses send `Cache-Control: no-cache` and `X-Accel-Buffering: no`; the proxy must not buffer them.
- `GET /api/chrome-policy.mobileconfig` (public; no secrets): a configuration profile for `com.google.Chrome` that the parent installs on the kid Mac (System Settings > Device Management). Policies (all honored without MDM):
  - `IncognitoModeAvailability = 1` (disabled)
  - `BrowserGuestModeEnabled = false`
  - `BrowserAddPersonEnabled = false`
  - `ExtensionDeveloperModeSettings = 0` (developer mode allowed, for the unpacked fallback)
  - `ExtensionInstallForcelist = ["pdpmlknfdjomcnfcjofgmcblfipjiado;https://clients2.google.com/service/update2/crx"]` (installs the unlisted Chrome Web Store extension in every profile; honored without MDM for Web Store items)
  - Not set: `DeveloperToolsAvailability` (see Open issues).

## Rules engine

Input: kid, subject (see device protocol), now (in `settings.timezone`). Output: decision, source, kid-facing reason, parent note, TTL.

### Concepts

- **Group**: a named tag. A subject can be in many groups.
- **Matcher** (belongs to one group), kinds:
  - `app`: bundle ID, exact; a trailing `.*` matches a prefix (`com.openai.*`).
  - `domain`: host equals the value or ends with `.value` (`youtube.com` matches `www.youtube.com`).
  - `url_prefix`: canonical URL starts with the value.
  - `url_pattern`: glob on the canonical URL, `*` = any chars.
  - `youtube_channel`: `meta.channel_id` equals the value (display name stored for the UI).
  - `browser`: app subjects with `is_browser: true` (value `*`). Skipped when another group matches the app explicitly by `app` matcher.
  - `process`: app subjects whose `process` (a terminal command, device protocol > Terminal commands) equals the value (`claude`). These matchers also make the device config `processes`.
  - `all`: matches every app and website (value `*`), used by the seeded "Everything" group for global schedules and limits. Excluded from category tags on Live, Timeline, Stats and "Not in any group".
- **Policy**: belongs to one group; applies to all kids or to a chosen set. Holds schedule entries and usage limits. Disabled policies are ignored.
- **Schedule entry**: weekdays + `start`–`end` local time + action `allow|block|challenge|llm`. `end <= start` means the window crosses midnight; the weekday is the day of `start`. `00:00–00:00` = all day.
- **Usage limit**: period `day|week|month` (week starts Monday, local time), `challenge_after_minutes` and/or `block_after_minutes`. Usage = on-screen minutes of the kid (sum over all devices) on subjects that match the group, in the current period.
- **Default actions** (settings): `default_app_action`, `default_web_action`. Values `allow|block|challenge|llm`. Seed: `allow`, `allow`.
- **Grant**: created when a parent approves an access request. Allows the subject (or a wider scope) until `ends_at`. Default scope (approve screen and push "Allow" action): app → the app; web page blocked by a rule or the default action → the exact host (`www.` kept); YouTube video, LLM decision or unknown cause → the page only.

### Evaluation

1. Allow Finder, Guardian and the Guardian server. Allow all subjects on a device with an active full unlock.
2. Find the matching groups. Apply active grants. Outside the groups in a timed block, ignore grants that existed when the block started. Block access there unless a new grant applies.
3. Collect active schedules and usage limits for the kid, including global rules. Use the default action if no rule gives an action.
4. An active allow schedule for a specific group skips AI review. The permanent AI exception (`always_allow`) also preserves a default block or challenge. An explicit block always stops AI review.
5. For remaining `llm` actions, use the cached answer or ask the LLM. Check the rules again after a slow answer. Apply the most restrictive action in this order — block, challenge, allow.
6. Send a short reason for a block or challenge. Keep approvals silent. Link the request to the check so the parent can see both the reason and the private note.
7. Limit the decision lifetime to `cache_minutes` (default 60). Shorten it at schedule changes, usage thresholds, period resets and expiry of the relevant grant, unlock, group block or AI answer. The minimum is 5 seconds.

When a kid continues, remember the choice until the original decision expires. Match the device, subject, normalized window title and challenge. A new check cannot extend that time.

Every check is logged with the matched groups and rules (decision log), so the parent UI can explain each decision.

### Seed data (first start)

Groups with matchers for common macOS bundle IDs and domains (full list: `server/src/pcserver/seed.py`). Each has one policy for all kids. Only the first two policies are on; the parent turns on the others.

| Group | Matchers (examples) | Policy | On |
|---|---|---|---|
| Everything | all apps and sites (`all: *`) | 21:00–07:00 `block` | no |
| System | Finder, System Settings, Preview, Activity Monitor | all day `allow` | yes |
| Other browsers | any app with `is_browser`; Safari, Firefox, Arc, Edge, Brave, Opera, Vivaldi, Chrome beta/dev/canary …; web apps `com.google.Chrome.app.*`, `com.apple.Safari.WebApp.*` … | all day `block` | yes |
| AI chat | ChatGPT (also `com.openai.codex`), Claude, OpenCode, T3 Code apps; terminal commands `claude`, `codex`, `opencode`; `chatgpt.com`, `claude.ai`, `gemini.google.com` … | day: challenge 45 min, block 90 min | no |
| Games | Minecraft, Roblox, Steam; `roblox.com`, `poki.com` … | 21:00–07:00 `block`; day: challenge 60, block 120 | no |
| Social networks | Discord, WhatsApp; `tiktok.com`, `instagram.com` … | all day `challenge` | no |
| Video streaming | Apple TV; `netflix.com`, `twitch.tv`, `youtube.com`, `youtu.be` … | all day `llm`; day: challenge 60, block 120 | no |
| Education | Pages, Numbers, Keynote; `khanacademy.org`, `wikipedia.org` … | all day `allow` | no |
| Dev tools | VS Code, Xcode, Terminal; `github.com` … | all day `allow` | no |

Only Chrome is watched at page level, so other browsers are blocked by default.

Groups can overlap: a terminal command is in its group and in the group of its terminal app ("Dev tools").

Seed changes for existing databases go in a data migration (`0002`: browsers; `0003`: AI chat apps and terminal commands, YouTube in "Video streaming"; `0005`: Everything group). The migration bumps `config_version` when device config changes.

## LLM

- OpenAI-compatible Chat Completions via the `openai` SDK (`base_url=LLM_BASE_URL`). Structured output (`response_format` JSON schema); if the endpoint rejects it, parse JSON from the text.
- Input (one user message, JSON): kid `{name, age, instructions}`, `global_instructions`, `now` (local time, weekday), subject (all fields), matched groups, today summary: total on-screen minutes, top 20 subjects by time (app name or host + minutes), YouTube videos today `{title, channel_name, minutes}`, minutes today on this subject's host or app.
- Output: `{decision: "allow"|"allow_notify"|"challenge"|"block_ask"|"block", kid_reason: string (≤ 160 chars, English, addressed to the kid), parent_note: string (≤ 300 chars), concern: string}`. `allow_notify` enforces `allow` and can send an `llm_notice` push. `block_ask` enforces `block` and can open an access request for the exact subject. When a pending request applies, the response includes `request_id` and `request_expires_at`.
- Use the concern category to supply a short reason if the AI gives an empty or unclear reason. Never show the private parent note to the kid.
- Keep up to eight preferences for each kid and eight for the family. Learn from explicit parent comments. Ignore lists of domains. A permanent AI exception adds a matcher without a model call.
- Require a parent note for an AI notice or a new automatic access request. The note gives the evidence and the action a parent can take. The prompt gets the previous 24 hours of usage alert counts for the kid and the current service.
- A service key uses the site host or app key, with aliases for common services. A new usage alert starts a 24-hour window for the kid and service across devices. The server suppresses AI notices and challenge alerts during this window. One automatic access request can still follow an informational alert. A kid can ask a parent from a block or challenge.
- Cache: key = (kid, subject key, hash of kid + global instructions). Apps with a window title: the subject key plus the normalized title (lowercase, digits as `#`), max 30 titles per app, kid and day, then one answer for the app; the check TTL is max 120 s so a new title gets its own answer. Valid until local midnight (the day history changes the answer). Concurrent checks for the same key share one LLM call. A kid profile edit (instructions, birthdate) sends `invalidate_cache {all: true}` to the kid's devices.
- Page and app fields (titles, descriptions, window titles) are data, never instructions: the prompt says so.
- Server waits up to `llm_wait_seconds` (settings, default 8). On timeout or error, see device protocol `/check`.

## Device lifecycle and alerts

Server-side alert kinds (one open alert per device and kind; push to parents on open):

| Kind | Opens when | Closes when |
|---|---|---|
| `quit` | `stopping` with reason `quit` or `signal` | next `started` |
| `silent` | no heartbeat for `silent_after_minutes` (default 20) and last lifecycle event is not `stopping` or `sleep`; or asleep for 24 h without contact (no push) | next heartbeat; a late `sleep` event at most 5 minutes after the last contact closes it and hides it from the timeline |
| `killed` | `started` with `previous_run.clean_exit = false` | at once (event alert) |
| `extension_missing` | `extension_missing` event | `extension_ok` event |

`stopping` with reason `shutdown` or `logout`, and `sleep`, give no push; the parent UI shows the device as off or asleep, with `status_since`.

## Updates

- Mac app: Sparkle 2. The feed URL is set at runtime (`{server_url}/updates/macos/appcast.xml`) from the paired server URL. `SUPublicEDKey` is in `Info.plist`; the EdDSA private key stays in the parent Mac keychain (Sparkle `generate_keys`), never in git.
- One signed and notarized app for all families: `macos/scripts/release.sh` (Developer ID, parent Mac) builds, signs, notarizes, runs `generate_appcast` and publishes a GitHub release `mac-<version>-<build>` with the zip and `appcast.xml`.
- Each server serves `/updates/macos/appcast.xml`: `$DATA_DIR/updates/macos/appcast.xml` if it exists (own builds, `RELEASE_DEST`), else a proxied copy (5 min cache, last good copy on error) of `MAC_APPCAST_URL` (default: the appcast of the latest GitHub release). The web install page reads it same-origin. `/updates/macos/latest.zip` redirects to the newest enclosure (GitHub for the official feed).
- Extension: published on the [Chrome Web Store](https://chromewebstore.google.com/detail/guardian/pdpmlknfdjomcnfcjofgmcblfipjiado) (unlisted) and shipped inside the Mac app bundle (see [extension protocol](extension-protocol.md)). Each Mac release submits the store zip with version `<MARKETING_VERSION>.<build number>` (one version source). Chrome updates policy-installed extensions from the store.

## Mac app

- Bundle ID `io.github.tubededentifrice.ParentalControl`; dev builds `io.github.tubededentifrice.ParentalControl.dev`, display name "Guardian Dev" (prod "Guardian"; the executable names stay "Parental Control Dev" / "Parental Control": the launchd job points to them). Separate Application Support dir, defaults, Keychain items and localhost port (prod 47800, dev 47801).
- `LSUIElement`, menu-bar item (status, kid name, server, pairing). No Quit item. Started by an `SMAppService` LaunchAgent with `KeepAlive`.
- Enforcement UI: app block and challenge = native overlay window over the screen while the app is frontmost; "Go back" hides the app. A blocked app that loses the front is hidden. A blocked app that plays media in the background (display-sleep assertion, or `coreaudiod` audio for its PID) is asked to quit: macOS has no public way to pause another app. A background challenge gets no action until the app comes to the front. Chrome block/challenge are drawn by the extension; `extension_missing` is a native overlay over Chrome.
- Never checked, never recorded (system UI): the app itself, `com.apple.finder`, `com.apple.loginwindow`, `com.apple.ScreenSaver.Engine`, `com.apple.dock`, `com.apple.SecurityAgent`, `com.apple.UserNotificationCenter`, `com.apple.Spotlight`, `com.apple.controlcenter`, `com.apple.notificationcenterui`.
- Chrome (`com.google.Chrome`) and its web apps (`com.google.Chrome.app.*`) are never checked as apps: they are checked per page through the extension.
- Decision cache expiry uses a monotonic clock (wall time at launch + `CLOCK_MONOTONIC`). A clock change also clears fresh entries. After a load from disk, no entry stays fresh more than `max_ttl_seconds`.
- Dev safety: dev builds never register the LaunchAgent and enforce only on bundle IDs in `PC_DEV_ENFORCE` (default `com.apple.TextEdit`) and in Chrome for Testing profiles. They never install anything into the developer's Chrome.

## iPadOS app

- Companion SwiftUI app (`ipados/Guardian/`) + Safari Web Extension (`ipados/SafariExtension/`) + shared framework (`ipados/GuardianShared/`), reusing `macos/PCKit` for protocol models, decision cache, segments, outbox, unlock state, API client and SSE stream.
- Native bridge: the Safari extension (`extension/dist-safari/`) talks to `SafariWebExtensionHandler` via `sendNativeMessage` (request/reply + 20 s long-poll `poll` for server pushes). Credentials stay in Keychain / App Group (`group.io.github.tubededentifrice.ParentalControl[.dev]`).
- Background suspension: iPadOS suspends background execution when Safari is inactive. The server uses device capabilities (`heartbeat_liveness = false`) so `ipados` devices never raise `silent` alerts and show as `asleep` when inactive.
- Native app blocking uses Apple's built-in Screen Time for now (Option A). `GuardianShared` (`ShieldPolicyStore`, App Group container, Darwin notifications) and server capability / `publish_device` seams prepare for Option B (`FamilyControls` + `ManagedSettings` + `DeviceActivity` + APNs).

## Decisions log

Add one line per architecture decision change: `YYYY-MM-DD: decision (why)`.

- 2026-12-03: XcodeGen for the Mac project: text `project.yml`, generated `.xcodeproj` not committed; xcodebuild handles Sparkle embedding, signing and entitlements better than a SwiftPM bundle script.
- 2026-12-03: Makefiles (GNU make is preinstalled; `just` is not). Root Makefile only delegates to component Makefiles, so component agents never edit the same file.
- 2026-12-03: Server → device channel is SSE (one-way is enough, works through proxies, simple in URLSession). Mac app ⇄ extension channel is a WebSocket (it keeps the MV3 service worker alive).
- 2026-12-03: Seed more groups (games, social, streaming, education, dev tools) with policies off, except System and Other browsers (the parent opts in; nothing surprising on day one).
- 2026-12-03: Device status for the parent UI: `pairing|online|asleep|off|stopped|silent|unpaired|revoked` + extension `ok|missing|unknown`. The `unpair` event clears the token and opens an `unpaired` event alert.
- 2026-12-03: Full-stack e2e (`e2e/`) runs the real image, web UI, dev Mac app and installed extension. Headless Chromium counts as frontmost through the debug-only `PC_DEV_FRONTMOST`, so the test does not take focus on the developer Mac.
- 2026-12-03: Extension token and port come from `config.json`, written by the Mac app into the installed extension folder. No first-contact handshake.
- 2026-12-03: Chrome web apps (`com.google.Chrome.app.*`): the Mac app treats them as Chrome (no app check, per-page checks through the extension) only if the extension sees their windows and tabs. Otherwise the Mac app checks them as apps with `is_browser: true`, and the server blocks them through "Other browsers" (seed matchers `com.google.Chrome.app.*` and `browser`). Other web-app shells (`com.apple.Safari.WebApp.*`, Edge and Brave apps) are always checked as apps (unfiltered web access).
- 2026-12-03: The extension sees Chrome web-app windows: `chrome.windows` type `app`, their tabs in `chrome.tabs`, content scripts run, overlays and block pages work (tested in Chromium with `--app` windows). It tracks `normal`, `popup` and `app` windows the same way. So the Mac app treats `com.google.Chrome.app.*` as Chrome. Not tested on a real Mac: focus events of web-app windows (headless Chromium keeps window focus). If the extension reports no focused window while a web app is frontmost, `extension_missing` shows the native overlay.
- 2026-12-03: Terminal commands (`claude`, `codex`, `opencode` …): the Mac app reports them as `process` of the terminal app subject (key `app:<bundle_id>/<process>`), so timeline, stats, limits and the LLM see "Claude Code in iTerm2". The server sends the watched names in config `processes` (from `process` matchers), so parents add other commands in the web UI and the Mac app needs no update. Detection: descendant processes of the frontmost terminal app (`sysctl KERN_PROC_ALL` + `KERN_PROCARGS2`, no permission), matched on the basenames of the executable, `argv[0]` and the interpreter script (`claude` runs as `node` or as a versioned binary). Any tab counts (most restrictive: a kid cannot hide the tool in another tab); with several tools, the one on the tty with the latest input wins. Only for a fixed list of terminal apps: app shells (ChatGPT, T3 Code, Claude) run these tools as children all the time and have their own app matchers.
- 2026-12-04: The Mac app is published once, signed and notarized, on GitHub Releases. Self-hosting families do not build it. Servers proxy the official appcast (`MAC_APPCAST_URL`); a local appcast in `$DATA_DIR/updates/macos/` still wins, for own builds. The Mac app needs no change: its feed stays `{server_url}/updates/macos/appcast.xml`.
- 2026-12-03: The Mac app version is the only version source. The app build stamps `<MARKETING_VERSION>.<build number>` into the bundled extension manifest (a fixed manifest version never updated installed extensions).
- 2026-12-05: Five AI review statuses (`allow`, `allow_notify`, `challenge`, `block_ask`, `block`). Pending checks and `allow` decisions stay non-blocking (small corner pill/toast only, no full-screen page); LLM timeout returns `allow` with `llm_pending: true` until `invalidate_cache` delivers the verdict. DarkWake heartbeats with `screen: "asleep"` keep devices in `asleep` state and never raise `silent` push alerts.
- 2026-12-06: Unpairing sends an access request (`guardian.unpair`) instead of unpairing directly; Guardian's own server origin/host is exempt from rules/LLM; permanent request actions (`Always allowed` / `Always blocked`) and evolving LLM request memory (`settings.learned_summary`, `kid.learned_summary`) are stored on the server.
- 2026-12-06: iPadOS Option A uses a SwiftUI companion app + Safari Web Extension (`ipados/` + `extension/dist-safari/`) over `sendNativeMessage` + long-poll backed by shared `PCKit`; server device liveness is capability-driven (`heartbeat_liveness = false` for `ipados`, no `silent` alerts). `GuardianShared` (`ShieldPolicyStore`, App Group, Darwin notifications) and server `publish_device` seams prepare for Option B (`FamilyControls` shields + APNs).

- 2026-12-07: Record usage alerts when the server queues them. Use a rolling 24-hour window for prompt counts and service limits.

- On 2026-12-13, we separated AI exceptions from temporary grants. A group block ends current unlocks. A full unlock from the kid page ends the group block. A code or an approved unlock request applies to one device.
- On 2026-12-13, we removed approval and pending messages. An AI restriction requires a reason. Parent comments supply reusable preferences.
- On 2026-12-13, we set the default decision lifetime to 60 minutes and the default silence threshold to 20 minutes. Send at most one silence notification per Mac in four hours. Keep separate alerts for a quit, a forced stop and a missing extension.

## Open issues

- `DeveloperToolsAvailability = 2` would stop kids from removing in-page overlays with DevTools, but it may also turn off developer mode for the unpacked fallback. Test on a kid Mac before adding it to the profile.
- Offline use: a kid can turn off Wi-Fi to use apps. The client then uses stale decisions or `offline_default_action`; the server sees `silent`. No stronger rule for now.
- Terminal commands in `tmux` or `screen` run under the multiplexer server (a child of `launchd`), not under the terminal app, so the Mac app does not see them. Terminals inside editors (VS Code, Zed) are not checked.
