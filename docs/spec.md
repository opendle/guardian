# Product specification

Source of truth for what the product must do. Owner: the parent (repo owner). Agents may add clarifications in the "Decisions" section, but must not remove requirements.

## Goal

Self-hosted smart parental control for two kids. Main goal: stop abuse (too much ChatGPT, stupid YouTube videos) while still allowing interesting content (for example Mark Rober yes, MrBeast no) without blocking everything. Simple yet powerful UX. Do not overengineer security: it runs at home.

## Context

- Kids use macOS only (an iPadOS client may come later: keep the device protocol platform-neutral).
- Browser: Chrome only. Other apps are used too (for example T3 Code, ChatGPT desktop).
- Kids are **admin users** on their Macs. We cannot fully prevent removal; we must **detect** it.
- Everything is self-contained and self-hosted in this repo. No external cloud services (libraries are OK). The LLM is an OpenAI-compatible endpoint configured by URL.
- The parent has an Apple Developer account. The Mac app is not published publicly.
- Server runs behind the parent's own HTTPS reverse proxy. The image serves plain HTTP; `PUBLIC_URL` sets the external origin (passkeys, web push, PWA need it).
- Kid-facing UI language: English.

## Parts

1. **Server**: Python backend + React frontend, shipped as one Docker image (plus docker-compose).
2. **Mac client**: tracks the focused application, asks the server for a decision (authorized / blocked / challenge), enforces it, reports usage.
3. **Chrome extension**: does the same for web pages (URL, title, description, rich metadata such as YouTube channel), because the Mac app cannot do this well alone.

## Requirements

### Decisions and caching
- Client asks the server for each focused app or page. Server answers allow / block / challenge.
- The client remembers a decision for the same app or full URL for up to 60 minutes by default. Parents can select 5 minutes to 24 hours. The server can shorten this time.

### Groups and rules
- Groups of apps/sites. Groups can overlap (an app or site can be in many groups; groups act like tags).
- Planning per group, for example: MON–FRI 20:00–24:00 block group A, allow group B, challenge group C, LLM decision for group D.
- Usage limits per group: per day / week / month, for example challenge after X min, block after Y min.
- Conflicting rules for one app/site: **the most restrictive wins**.

### People and devices
- One or more parents/guardians. Kid profiles. Devices per kid.
- Kid profile: name, birthdate, custom instructions (passed to the LLM).
- Global instructions common to all kids (passed to the LLM).
- Pairing: parent opens a kid, adds a device, chooses a device name, gets a device code. On the Mac, enter the server URL + device code.

### Parent web UI
- Web based, responsive, simple. Installable to the phone home screen (PWA).
- Auth: passkeys only. A server command creates magic links to register new adults.
- Full history per kid as a timeline + stats (for example how long YouTube in an interval). The timeline shows clearly how long each page/app was used, counting **only on-screen time** (a hidden tab or masked content does not count).
- Browser push notifications to parents to review / approve / refuse access requests. Must work on mobile when added to the home screen.
- Real-time page: what each kid does now (current tab/app + recent history). Can show many kids at the same time (home-schooling supervision).

### Kid-facing behavior
- Approvals and pending checks show no message.
- A block shows a short reason. The kid can ask a parent for access.
- A challenge uses a different color. It shows a short reason. The kid can continue, go back or ask a parent.
- The parent sees the reason and any private AI note with the request. History shows the challenge and the response together.
- **LLM decision**: the LLM gets the full URL details or app, kid details (age — not birthdate —, parent instructions, global instructions), and the history for the day (for example YouTube used that long, which video titles, how long each). The LLM outputs the decision (allow / challenge / block + reason). Model is likely `gpt-6-luna`. Configured via `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` (local test values in the gitignored `.env`; never commit the key).

### Tamper detection
- Client sends a message to the server when it quits. Kids will not hard-kill the app, but do not make it too easy either.
- Parents must know when protection is off (client quit, client silent, extension missing/disabled).

### Updates
- The Mac app and the extension update automatically, without public store publishing.

## Process rules
- Agents own everything: structure, tooling, skills, instructions. Keep them clean and current.
- Commit directly to `main` when a task is complete, then push to `origin`.

## Decisions

Architecture decisions live in `docs/architecture.md`. Add short product-level clarifications here.

- 2026-12-03: AI tools in a terminal (Claude Code, Codex, OpenCode) count as "AI chat", not as the terminal app. Parents add other terminal commands to any group.
- 2026-12-03: YouTube is in "YouTube" (AI decides per video) and in "Video streaming" (time limits). "Video streaming" stays off until a parent turns it on.
- 2026-12-03: The parent web app uses the full screen width on large screens.
- 2026-12-04: Guardian is open to other families, self-hosted only. The project publishes the signed Mac app (GitHub Releases) and the server image (`ghcr.io/tubededentifrice/guardian`). Families run the image and install the app from their server. They build nothing.
- 2026-12-05: YouTube is part of "Video streaming" by default (all-day AI review + daily limits), not a separate default group.
- 2026-12-06: iPadOS support starts with Option A (companion app + Safari Web Extension for web and YouTube review; Apple Screen Time handles native apps), designed so Option B (`FamilyControls` app shields) can be added later.
- 2026-12-07: AI review sends a notice or requests approval only when there is a specific, serious concern that a parent can act on. Limit repeat usage alerts for each kid and service.

- On 2026-12-13, we added **Always skip AI**. This exception and an active group allow schedule skip AI review. Blocks, challenges, downtime and usage limits still apply.
- On 2026-12-13, we added **Block except…** for one or more kids. Normal rules apply in the selected groups. Parents can approve temporary exceptions, change the groups or end time, or end the block.
- On 2026-12-13, we added **Unlock** for all paired devices of one kid. This ends the group block. Open pages resume in place when the browser permits it.
