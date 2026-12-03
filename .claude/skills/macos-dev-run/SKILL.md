---
name: macos-dev-run
description: Run the Mac app dev build against a local server, pair it, and test enforcement and the extension socket safely on the developer Mac. Use to check Mac app behavior in the real app, or to review kid-facing screens.
---

# Run the Mac dev build

The developer Mac is not a kid Mac. The dev build (`io.github.tubededentifrice.ParentalControl.dev`) never registers the LaunchAgent, never runs Sparkle, never opens the developer's Chrome, and shows overlays only for `PC_DEV_ENFORCE` apps (default TextEdit) and Chrome for Testing. It still checks and records every app against the paired server.

## UI review (no window on screen)

`make -C macos snapshots` renders every overlay and setup screen (light and dark) to `macos/build/snapshots/*.png`. Use it after each UI change.

## Live run

1. Server: skill `run-server`. Another agent may use port 8787: you can run your own instance with `DATA_DIR=<temp dir>` and `--port <free port>` (`uv run uvicorn pcserver.main:factory --factory --host 127.0.0.1 --port <port>` in `server/`).
2. Parent API access without a passkey: create an adult and a session with `pcserver.auth.sessions.create_session` in a short `uv run python` script on the same `DATA_DIR`; send the token as cookie `pc_session`. Then `POST /api/kids`, `POST /api/kids/{id}/devices` (gives `code`), `POST /api/groups` with an `app` matcher `com.apple.TextEdit`, `POST /api/groups/{id}/policies` with `{"schedule":[{"start":"00:00","end":"00:00","action":"block"}]}`.
3. Run without a window: `PC_PAIR_SERVER=http://127.0.0.1:<port> PC_PAIR_CODE=<code> "macos/build/DerivedData/Build/Products/Debug/Parental Control Dev.app/Contents/MacOS/Parental Control Dev"` (after `make -C macos build-dev`). Debug logs go to stderr (`[pc] …`): frontmost subject, decisions, overlay show/hide, extension connections.
4. Overlay check: only if TextEdit is not already in use by the developer. `open -a TextEdit`, wait 3 s, list windows of "Parental Control Dev" with `CGWindowListCopyWindowInfo` (layer 26 = overlay; no Screen Recording needed), then `pkill -x TextEdit`. Keep it short: the overlay covers all screens.
5. Grants and stream: `POST /api/kids/{id}/grants {"minutes":5,"scope":{"kind":"app","value":"com.apple.TextEdit"}}` must hide the overlay within 2 s (`invalidate_cache` → re-check).
6. Extension end to end: load `~/Library/Application Support/io.github.tubededentifrice.ParentalControl.dev/ChromeExtension` in Playwright Chromium (`launchPersistentContext` with a temp profile, `--load-extension`, `channel: "chromium"`, headless). The log shows `extension … connected`; a blocked URL redirects to `blocked.html`.
7. Stop with Ctrl-C or `pkill -INT -x "Parental Control Dev"` (sends `stopping`, reason `signal`). Then `make -C macos clean-dev-state`, stop the server, delete the temp data dir and profiles.
