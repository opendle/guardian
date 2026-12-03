---
name: macos-dev-run
description: Run the Mac app dev build against the local server, pair it, and test enforcement safely on the developer Mac. Use to check Mac app behavior in the real app (overlays, pairing, usage, extension socket).
---

# Run the Mac dev build

The developer Mac is not a kid Mac. The dev build (`io.github.tubededentifrice.ParentalControl.dev`) never registers the LaunchAgent, runs Sparkle, or opens the developer's Chrome, and shows overlays only for `PC_DEV_ENFORCE` apps (default TextEdit) and Chrome for Testing.

1. Start the server (skill `run-server`): `make -C server dev` → `http://127.0.0.1:8787`.
2. Get a device code: create a kid and a device through the parent API, or `uv run pc-admin` in `server/` (see `server/AGENTS.md`).
3. Build and run in the foreground: `make -C macos dev`. To enforce other apps: `PC_DEV_ENFORCE=com.apple.TextEdit,com.apple.calculator make -C macos dev`.
4. Pair: the window opens at first start. Server `http://127.0.0.1:8787`, the code.
5. Test: open TextEdit. Add a `block` or `challenge` rule for `com.apple.TextEdit` in the server. The overlay shows while TextEdit is frontmost. Cmd-Tab away hides it.
6. Extension socket: `ws://127.0.0.1:47801/ext/v1`, token in `~/Library/Application Support/io.github.tubededentifrice.ParentalControl.dev/ChromeExtension/config.json`. Load that folder only in Chrome for Testing or Playwright Chromium with a temp profile.
7. Logs: `log stream --predicate 'subsystem == "io.github.tubededentifrice.ParentalControl"' --level info`.
8. Stop with Ctrl-C (sends `stopping`, reason `signal`). Then `make -C macos clean-dev-state`. Stop the server.
