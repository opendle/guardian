# Device protocol v1

Contract between a paired device (Mac app or iPad app) and the server. Platform-neutral. Example payloads: [`contracts/device/v1/`](../contracts/device/v1). Change procedure: `.claude/skills/api-contract-change`.

## Conventions

- Base: `{server_url}/api/device/v1`. `server_url` = what the parent types at pairing (the server `PUBLIC_URL`), no trailing slash.
- JSON, UTF-8. Field names `snake_case`. Unknown fields: ignore (both sides). Optional fields may be absent or `null`.
- Auth: `Authorization: Bearer <device_token>` on all routes except `/pair`.
- Times: RFC 3339 UTC with milliseconds, `2026-12-03T18:04:05.123Z`.
- IDs: UUID strings. Client-made IDs (segments, events) are UUIDv4 or v7 and make writes idempotent.
- Every request sends `User-Agent: ParentalControl/<client_version> (<platform> <os_version>)`.
- Errors: HTTP status + `{"error": {"code": "<snake_case>", "message": "<text>"}}`.
  - `401 device_unknown` or `401 device_revoked`: the client deletes its token, stops enforcing, and shows the pairing screen.
  - `400 invalid_request`, `404 not_found`, `429 rate_limited` (`Retry-After` header), `5xx`: retry with backoff (1 s, 2 s, 4 s … max 60 s).
- Clock skew: requests that carry client times also carry `sent_at`. The server computes `offset = server_now - sent_at` and, if `|offset| > 5 s`, adds it to the client times of that request.

## Subject

What is on screen. Two kinds.

App:

| Field | Type | Notes |
|---|---|---|
| `kind` | `"app"` | |
| `bundle_id` | string | required |
| `app_name` | string | localized display name |
| `window_title` | string? | focused window title, if available |
| `is_browser` | bool? | `true` when the app can open `https:` URLs (`NSWorkspace.urlsForApplications(toOpen:)`): a web browser or a web-app shell. Never sent for Chrome itself. The server matches it with `browser` matchers (seed group "Other browsers") |
| `process` | string? | a terminal command from config `processes` that runs in this terminal app (see [Terminal commands](#terminal-commands)). The server matches it with `process` matchers |
| `process_name` | string? | display name of `process` (its config `label`) |

Web:

| Field | Type | Notes |
|---|---|---|
| `kind` | `"web"` | |
| `url` | string | canonical URL (rules below) |
| `title` | string | `document.title` |
| `description` | string? | meta description or `og:description`, max 500 chars |
| `meta` | object | `{site: "youtube"\|null, lang?, og_type?, og_site_name?}` plus site fields |

YouTube `meta` fields (`site = "youtube"`): `video_id?`, `channel_id?`, `channel_name?`, `channel_handle?`, `duration_seconds?`, `is_short?`, `is_live?`, `page: "watch"|"shorts"|"channel"|"search"|"home"|"other"`.

**Subject key** (cache key, log key): `app:<bundle_id>`, `app:<bundle_id>/<process>` when `process` is set, or `web:<url>`.

### Terminal commands

A command-line tool (for example `claude`) runs inside a terminal app, so the frontmost app is the terminal. The client reports the tool as the `process` of the terminal app subject.

- Terminal apps: Terminal, iTerm2, Ghostty, Warp, WezTerm, kitty, Alacritty, Hyper, Tabby, Rio (client list). Other apps get no `process`.
- Watched names: config `processes`. The client looks only for these names.
- Search: the processes that descend from the terminal app process (iTerm2: also from its `iTermServer` processes). Stopped (`Ctrl-Z`) and zombie processes do not count.
- A process has name N when one of these basenames equals N: its executable path, its `argv[0]`, or, for a script interpreter (`node`, `bun`, `deno`, `python*`, `ruby`, `perl`), its script `argv[1]` without `.js`, `.mjs`, `.cjs`, `.ts`, `.py`.
- Several watched commands run (for example in different tabs): the client reports the one whose terminal device (tty) had the most recent input.
- No watched command runs: the plain app subject.
- The client scans at most once per second, only while a terminal app is frontmost.

**Canonical URL** (computed by the client that reads the page; the server treats `url` as opaque):
1. Lowercase scheme and host. Remove default port. Remove the fragment.
2. Remove query params `utm_*`, `fbclid`, `gclid`, `mc_cid`, `mc_eid`, `si`. Keep other params in their order.
3. YouTube: hosts `youtube.com` and `m.youtube.com` → `www.youtube.com`. On `www.youtube.com`: `/watch` keeps only `v`; `/shorts/<id>` has no query; `/results` keeps only `search_query`; `/playlist` keeps only `list`; other paths have no query. `youtu.be/<id>` → `https://www.youtube.com/watch?v=<id>`. Other YouTube hosts (`music.youtube.com`): rules 1–2 only.
4. Non-http(s) pages (`chrome://`, `about:`, `file:`): URL as is, no query rules.

Test vectors: `contracts/url-canonicalization.json`.

## Pairing

`POST /pair` (no auth). Codes: 8 chars from `23456789ABCDEFGHJKMNPQRSTVWXYZ`, shown as `XXXX-XXXX`; input is case-insensitive and ignores `-` and spaces; valid 15 min; single use. Rate limit: 10 failed attempts per IP per 10 min.

Request: `{code, platform: "macos"|"ipados", os_version, client_version, hardware_model?}`
Response 200: `{device_id, device_token, device_name, kid: {id, name}, server_time}`
Errors: `404 code_invalid` (unknown, used or expired).

The client stores `server_url`, `device_id`, `device_token` (Keychain). One pairing per app install; a new pairing replaces the old one.

Platform behavior:
- `macos`: continuous heartbeat and lifecycle events (`started`, `stopping`, `sleep`, `wake`, `extension_missing`, `extension_ok`). Missing heartbeats open a `silent` alert.
- `ipados`: iPadOS suspends background execution when Safari or the app is not active. The server does not open `silent` alerts when heartbeats stop; the device shows as `asleep` after `min(5, silent_after_minutes)` minutes. Option B (future) may add `capabilities` on `/pair` and a push token route for native app shields.

## Config

`GET /config` → 200:

```json
{
  "config_version": 42,
  "unlocked_until": null,
  "device": {"id": "…", "name": "Alice MacBook"},
  "kid": {"id": "…", "name": "Alice"},
  "timing": {
    "heartbeat_seconds": 60,
    "segment_flush_seconds": 15,
    "idle_seconds": 120,
    "extension_missing_seconds": 20,
    "check_timeout_seconds": 12,
    "pending_ui_delay_ms": 400,
    "max_ttl_seconds": 3600,
    "stale_cache_max_seconds": 86400
  },
  "offline_default_action": "challenge",
  "processes": [{"name": "claude", "label": "Claude Code"}]
}
```

`processes`: terminal commands to look for (see [Terminal commands](#terminal-commands)), from all `process` matchers. `name` is lowercase. `label` is the matcher label, else `name`. A change to `process` matchers changes `config_version`.

The optional `unlocked_until` gives the end of a full unlock in UTC. A parent can unlock all paired devices for one kid. A new group restriction ends the unlock. The server sends `config_changed` and `invalidate_cache` for these changes. The client checks all blocked pages again when an unlock starts or ends.

The client fetches config at start, on `config_changed`, and on each stream (re)connect.

## Check

`POST /check`

Request: `{subject, sent_at}`
Response 200:

| Field | Type | Notes |
|---|---|---|
| `check_id` | uuid | |
| `subject_key` | string | |
| `decision` | `allow`\|`block`\|`challenge` | |
| `source` | `rule`\|`llm`\|`default`\|`grant` | |
| `reason` | string? | kid-facing, show as is |
| `ttl_seconds` | int | 5–86400 |
| `llm_pending` | bool | true when the LLM did not answer in time (see below) |
| `request_id` | uuid? | set when AI `block_ask` created or reused a pending access request |
| `request_expires_at` | ts? | expiry of `request_id` |

Client rules:
- Cache by exact subject key for `ttl_seconds`. A cache hit makes no request.
- On TTL expiry, if the subject is still on screen, check again at once (schedule boundaries and limits apply on time because the server lowers the TTL).
- Keep pending checks and approvals silent. Show the reason for each block or challenge.
- Server waits up to `llm_wait_seconds` (8) for the LLM. On timeout, it answers `allow`, source `default`, no reason, `ttl_seconds: 60`, `llm_pending: true`, and keeps the LLM call running. When the LLM answers, the server sends `invalidate_cache {keys: [subject_key]}` on the stream; the client checks again and gets the cached LLM answer. When the LLM is not configured or fails, it answers `challenge`, `llm_pending: false`.
- Client timeout `check_timeout_seconds` (12) or no network: use the last cached decision for this key if its source differs from `grant` and it is younger than `stale_cache_max_seconds`, else `offline_default_action`. Local fallback decisions: source `default`, `check_id: null`, cache 60 s.
- A `challenge` the kid continued stays accepted until the cache entry expires (no repeat challenge on each focus).

## Usage

`POST /usage`

Request: `{sent_at, segments: [{id, subject, started_at, ended_at, open, background?}]}` → `200 {accepted: <n>}`

- A segment = continuous on-screen time of one subject on this device. The server upserts by `id`: the client sends the open segment again with a later `ended_at` every `segment_flush_seconds`, then once more with `open: false`.
- An `open: true` version only extends the stored segment. The `open: false` version is final: its `started_at` and `ended_at` replace the stored ones, so it can end earlier than an open version (for example at the last input when idle starts). The server ignores `open: true` versions that arrive after the final version.
- `background: true` (default `false`): media plays in a subject that is not on screen (a Chrome tab that plays media and is not the active tab of the focused window; an app that is not frontmost and plays media). A background segment can overlap other segments. Same flush rules. The server counts it for group usage limits and shows it in the timeline, but not in total screen time. The client checks background subjects like on-screen subjects and enforces the decision on them (pause media, block page).
- On-screen means all of:
  - screen unlocked, display awake, no screensaver, user session active (not fast-user-switched away);
  - app: it is frontmost; web: Chrome is frontmost, the subject is the active tab of the focused Chrome window;
  - not idle. Idle = no keyboard/mouse input for `idle_seconds` AND no media playing (web: the tab is audible or has a playing `<video>`/`<audio>`; app: the app holds a `PreventUserIdleDisplaySleep` power assertion). When idle starts, the open segment ends at the last input time, or at the last time it played media if that is later.
- Subject change closes the open segment and opens a new one. Both are sent at once (the live page updates in about 1 s). For an app subject, a new `window_title` is a subject change too: one segment per window or document. A missing `window_title` keeps the open segment. The server shows the `window_title` of each segment in the history.
- Chrome frontmost with no focused window or no extension state: no segment.
- Exempt system UI (see architecture) gives no segment and no check.
- Offline: queue segments on disk (max 7 days), send in batches of up to 500 when back online, oldest first.

## Challenge response

`POST /challenge-responses`

Request: `{id, check_id?, subject, choice: "continue"|"go_back", at, sent_at}` → `204`. If parents enable challenge alerts, the server can send an alert on `continue`. It skips the alert if it queued a usage alert for the same kid and service in the last 24 hours or the check records an AI failure.

## Access request

`POST /access-requests`: from a block or challenge screen ("Ask a parent"). Bypasses the LLM.

Request: `{id, check_id?, subject, message?}` (`message` max 300 chars) → `201 {request_id, status: "pending", expires_at}`. Same `id` twice → same request, no second notification. The client makes `id` once per "Ask a parent" action and sends the same `id` on each retry (web: the extension `request_id`). Unanswered requests expire after 60 min.

`GET /access-requests/{request_id}` → `{request_id, status: "pending"|"approved"|"denied"|"expired", grant?: {ends_at, scope}}`. Use after a stream reconnect for requests still shown as pending.

`grant.scope`: `{kind: "subject"|"app"|"domain"|"youtube_channel"|"group"|"unlock"|"unpair", value, label}`. Special system requests use app bundle IDs `guardian.unlock` (full unlock) and `guardian.unpair` (request to unpair this Mac; approving sends `unpaired` and clears the device token).

## Unlock

A parent makes a one-time unlock code for a kid in the web app (`POST /api/kids/{kid_id}/unlock-codes {minutes}`): 6 digits, valid 10 min, one use, any device of that kid. On the Mac, the menu item "Unlock This Mac…" sends it.

`POST /unlock` Request: `{code, sent_at}` (digits; spaces are ignored) → 200 `{until, minutes}`. Errors: `404 code_invalid` (unknown, used, expired, or for another kid), `429 rate_limited` (5 failures per device per 10 min). The server records a device event `unlocked {until, minutes, unlock_code_id}` and shows the device as unlocked until `until`.

While unlocked, the client:
- shows no overlay and asks the server nothing: it answers each extension `check` with `allow` (source `unlock`) and does not check apps;
- sends no segments (a parent uses the Mac) and no `subject_key` in heartbeats;
- sends no `extension_missing`.

The client uses its monotonic clock to compare the time with the UTC end time from the server. A clock change during the session cannot extend the unlock. "Lock Now" in the menu ends it early and sends the event `relocked {}`. At the end, the client sends `recheck {all: true}` to the extension and checks the front app again.

## Messages

A parent sends a short note to one or more kids (`POST /api/messages`). Each kid has at most one active message at a time; a new message replaces the previous one. Messages expire after 24 hours.

- Delivery: the server sends a `message` event on `/stream` to all paired devices of the kid. On stream connect, the server also sends any active unanswered, unacknowledged message right after `hello`.
- Dismissal: when a parent dismisses the message or another device of the kid answers it, the server sends `message_dismissed {message_id}` on `/stream`.

`POST /messages/{message_id}/respond`:

Request: `{action: "ack"|"reply", body?: string}` (`body` is required for `"reply"`, max 500 chars) → `200 {message_id, status: "acknowledged"|"replied"}`. Errors: `404 not_found`, `400 invalid_request`. Idempotent on retries.

- `ack`: the kid acknowledged the note ("Got it"). The server hides it on the kid's other devices and updates the parent UI.
- `reply`: the kid sent a reply. The server hides the note on the kid's other devices, notifies parents via Web Push (`kid_reply`), and updates the parent UI.

## Stream

`GET /stream` (SSE, `Accept: text/event-stream`). Server events (`event:` name, `data:` JSON):

| Event | Data | Client action |
|---|---|---|
| `hello` | `{config_version, server_time}` | refetch config if version changed; clear decision cache; refresh pending requests |
| `invalidate_cache` | `{keys?: [subject_key], all?: bool}` | drop those entries; re-check the subject on screen if dropped |
| `config_changed` | `{config_version}` | refetch config |
| `request_resolved` | `{request_id, status, grant?}` | update the block or challenge screen. On approval, check the subject again before restoring access |
| `message` | `{message_id, sender_name, body, created_at, expires_at}` | show the parent message card with Got it / Reply |
| `message_dismissed` | `{message_id}` | hide the message card if it shows `message_id` |
| `unpaired` | `{}` | as `401 device_revoked` |

- Server sends a comment line `: ping` every 25 s. Client reconnects when nothing arrives for 60 s.
- Reconnect backoff: 1 s, 2 s, 5 s, 10 s, 30 s max. No `Last-Event-ID` replay: `hello` resets client state.
- Rule or grant changes make the server send `invalidate_cache {all: true}` to affected devices.

## Heartbeat

`POST /heartbeat` every `heartbeat_seconds`.

Request:

```json
{
  "sent_at": "…",
  "session_id": "…",
  "state": {
    "screen": "active|locked|asleep",
    "idle": false,
    "subject_key": "web:https://www.youtube.com/watch?v=abc",
    "extension": {"status": "ok|missing|unknown", "version": "1.2.0", "instances": 1},
    "queue_length": 0
  }
}
```

Response 200: `{server_time, config_version}`. Updates `device.last_seen_at`; not stored as an event.

## Events

`POST /events`: lifecycle and tamper. Request `{sent_at, events: [{id, type, at, session_id, data}]}` → `200 {accepted}`. Upsert by `id`. Queue offline like segments; send lifecycle events before segments.

`session_id`: new UUID at each app launch.

| Type | `data` | When |
|---|---|---|
| `started` | `{client_version, os_version, boot_time, previous_run: {session_id?, last_alive_at?, clean_exit: bool}}` | at launch, after config |
| `stopping` | `{reason: "quit"\|"signal"\|"logout"\|"shutdown"\|"update"}` | app exit (`applicationWillTerminate`, SIGTERM handler, `NSWorkspace.willPowerOffNotification`); send with a 2 s timeout, also keep it queued |
| `sleep` | `{}` | `NSWorkspace.willSleepNotification`. Hold sleep until it is sent (max 2 s). A `sleep` that arrives late (after a `silent` alert opened) closes that alert |
| `wake` | `{}` | `NSWorkspace.didWakeNotification` |
| `extension_missing` | `{since}` | Chrome frontmost and no extension instance reported a focused window for `extension_missing_seconds` |
| `extension_ok` | `{version}` | first good extension state after `extension_missing` |
| `unpair` | `{}` | legacy client self-unpair (current Mac app requests unpair via `/access-requests` instead) |
| `relocked` | `{}` | "Lock Now" ended an unlock early (see [Unlock](#unlock)) |

`clean_exit`: the client writes a "running" marker at launch and removes it after sending `stopping`. Marker present at launch → `clean_exit: false`. Same `boot_time` as the previous run + `clean_exit: false` = app killed; different `boot_time` = Mac crashed or lost power. The server shows both, notifies `killed` for both.

## Updates (not under `/api`)

Sparkle feed: `{server_url}/updates/macos/appcast.xml`. No auth.

## Changes

- 2026-12-13: Clarify iPad inactivity, offline grants, unlock expiry and checks after approval (server, Mac, iPad and extension).

- 2026-12-13: Add optional `unlocked_until` to config. Use the configured cache duration. Keep approvals silent and show reasons for restrictions (server, Mac, iPad and extension).

- 2026-12-03: v1 first version.
- 2026-12-03: app subject `is_browser`; segment `background`; final `open: false` segment version wins (may shrink); stable access request `id` on retries; late `sleep` closes `silent` (mac must act; server done).
- 2026-12-03: app subject `process` and `process_name` (terminal commands), subject key `app:<bundle_id>/<process>`; config `processes` (server and mac must act).
- 2026-12-03: `POST /unlock`, event `relocked` (server and mac done).
- 2026-12-06: unpair requests via `/access-requests` (`bundle_id: "guardian.unpair"`, scope `unpair`); approving sends `request_resolved` + `unpaired` (server, web and mac done).
- 2026-12-06: app segments split on `window_title` change; the server stores and shows `window_title` per segment (server and mac done).
- 2026-12-06: `platform` adds `"ipados"` (`pair-ipados.json`); `ipados` devices do not open `silent` alerts when suspended (server, web, mac, ipados must act).
- 2026-12-07: parent-to-kid messages: stream events `message` and `message_dismissed`, plus `POST /messages/{message_id}/respond` (`message-respond.json`) (server, web, mac done; ipados ignores unknown).
- 2026-12-07: Limit repeat usage alerts per kid and service (server).
