# e2e/

Owner: integration (any agent may run it; fix the component that breaks). Full-stack test as a parent uses the product: the real Docker image, the web UI with a virtual passkey, the dev Mac app paired through its own setup window, and the extension that the app installs. Skill: `full-stack-e2e`.

## Layout

| Path | What |
|---|---|
| `run.sh` | Builds (image, extension, dev app), starts the container on a temp data dir, runs Playwright, then cleans up (container, dev app, `clean-dev-state`, temp profiles). Logs go to `test-results/mac.log` and `test-results/server.log`. |
| `tests/stack.spec.ts` | Serial steps: sign-up, kids, pairing, rules, allow, challenge, block → ask → approve, deny, AI decision, on-screen time and limit, extension missing, live page, quit, kill -9. |
| `tests/lib.ts` | Helpers: `pc-admin` in the container, dev app process and log, kid Chromium, test pages (`*.test` hosts), local Web Push service that decrypts payloads, simulated second device, decision log reads. |
| `mac/ax.swift` | Drives the dev app setup window through Accessibility (`pair`, `press`, `dump`). |

## Commands (keep `Makefile` in sync)

| Target | Does |
|---|---|
| `make setup` | `pnpm install`, Playwright Chromium |
| `make run` (= `make test`, root `make e2e-stack`) | `./run.sh` (about 5 min) |
| `make lint` | `tsc` |

Env for `run.sh`: `E2E_LLM=1` (real LLM: two YouTube checks, key from the repo-root `.env`), `E2E_PORT` (default 18790), `E2E_SKIP_BUILD=1`. Extra arguments go to `playwright test`.

## Rules

- Safe on the developer Mac: dev build only, temp Chromium profiles only, nothing installed. The dev app runs with `PC_DEV_FRONTMOST=com.google.chrome.for.testing`, so on-screen time is counted in headless Chromium without focus. Only the extension-missing step opens a Chromium window and the dev app overlay, for about 5 s.
- The terminal that runs the test needs Accessibility (System Settings > Privacy & Security > Accessibility) for `ax.swift`.
- Never use ports 47800/47801 or 8787 for test servers. `run.sh` refuses to start if the dev app already runs.
- Test pages use `*.test` hosts, mapped to a local server with `--host-resolver-rules`. Only YouTube goes to the network.
- Push: the test registers a subscription that points to a local push service (`host.docker.internal`), the same API call the PWA makes. A real browser push service (FCM, APNs) is not tested.
