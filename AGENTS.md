# Guardian

Self-hosted parental control: server + parent PWA (Docker), macOS menu-bar agent, Chrome extension. Read first: [docs/spec.md](docs/spec.md) (requirements), [docs/architecture.md](docs/architecture.md) (decisions, rules engine).

## Repo map

| Path | What | Owner agent | Details |
|---|---|---|---|
| `server/` | FastAPI backend, rules engine, LLM, admin CLI | server | [server/AGENTS.md](server/AGENTS.md) |
| `deploy/` | Dockerfile, docker-compose, `.env.example` | server | [deploy/AGENTS.md](deploy/AGENTS.md) |
| `web/` | Parent PWA (React, Vite) | web | [web/AGENTS.md](web/AGENTS.md) |
| `macos/` | Mac menu-bar agent (SwiftUI, XcodeGen, Sparkle) | mac | [macos/AGENTS.md](macos/AGENTS.md) |
| `ipados/` | iPadOS companion app + Safari Web Extension (SwiftUI, XcodeGen) | ipados | [ipados/AGENTS.md](ipados/AGENTS.md) |
| `extension/` | Chrome MV3 and Safari Web Extension | extension | [extension/AGENTS.md](extension/AGENTS.md) |
| `e2e/` | Full-stack test: Docker image, web UI, dev Mac app, extension | shared | [e2e/AGENTS.md](e2e/AGENTS.md) |
| `site/` | Public website guardian.opendle.com (Hugo, nginx image) | site | [site/AGENTS.md](site/AGENTS.md) |
| `docs/` | Spec, architecture, protocols, data model, [self-hosting guide](docs/guide/README.md) (published on the site) | shared | |
| `contracts/` | Canonical protocol examples, used by tests on both sides | shared | [contracts/README.md](contracts/README.md) |
| `.claude/skills/` | Repeatable workflows | shared | |
| `scripts/commit` | Path-limited commit + push | shared | |

Contracts (build against these, not against another component's code):
- [docs/device-protocol.md](docs/device-protocol.md): Mac app ⇄ server.
- [docs/extension-protocol.md](docs/extension-protocol.md): extension ⇄ Mac app.
- [docs/data-model.md](docs/data-model.md): server entities.
- `server/openapi.json`: parent API (server → web types).

## Build, test, run

Root `Makefile` delegates to `<component>/Makefile`. Targets every component keeps: `setup dev test lint fmt build`.

```sh
make setup            # git hooks + all deps
make dev              # server :8787 + web :5173
make test | lint | fmt | build
make server-test      # one component: <server|web|extension|macos|ipados|site>-<setup|test|lint|build>
make openapi          # export server/openapi.json, regenerate web types
make docker           # build the image; make docker-up / docker-down
make e2e-stack        # full stack: image + web UI + dev Mac app + extension (skill full-stack-e2e)
make site-test        # public site image + route checks; make -C site deploy (skill public-site)
```

| Port | Use |
|---|---|
| 8787 | server (dev and container) |
| 5173 | web dev (Vite; proxies `/api`, `/updates`, `/healthz` to 8787) |
| 47800 | Mac app localhost WebSocket (prod build) |
| 47801 | Mac app localhost WebSocket (dev build) |
| 8799 | web e2e server (`make -C web e2e`) |
| 18790 | full-stack e2e container (`make e2e-stack`, `E2E_PORT`) |
| 1313 | public site preview (`make -C site dev`) |

Dev `PUBLIC_URL=http://localhost:5173`. Dev data: `server/.data/`.

## Parallel work in one checkout

Several agents work at the same time in this one checkout, on `main`.

- Edit only your component dir. Edit shared files (`docs/`, `contracts/`, root files, `.claude/`) only when needed: re-read the file right before the edit, make a small edit, commit it at once.
- Do not edit or format files of another component. If you need a change there, write it in your final report (or in the contract docs if it is a contract change).
- Commit with path-limited commits only: `scripts/commit "Message" <path>...` (skill `commit-to-main`). Manual form: `git add <paths> && git commit -m "..." -- <paths>`, then `git push origin main`.
- Never: `git add -A`, `git add .`, `git commit -a`, `git stash`, `git reset`, `git checkout -- .`, `git restore .`, `git rebase`, `git pull --rebase`, `git clean`, `git push --force`. These touch the work of other agents.
- `index.lock` exists: wait 0.5 s and retry (the script does it). Never delete the lock.
- Commit when a task is complete and its tests pass. Push after each commit.
- Before you start a task: `git log --oneline -15 -- docs contracts` to see contract changes.
- Contract change: skill `api-contract-change`.

## Writing rules

- Docs, comments, commit messages, UI text, PR text: ASD-STE100 Simplified Technical English. Short sentences, active voice, one instruction per sentence.
- Concise. No filler, no restating the code.
- Code comments only for facts that are not obvious from the code (why, constraints, platform quirks).

## UI/UX rules (owner's top priority)

- UI/UX is the most important part. Every screen must be very clear, usable, beautiful and refined.
- No helper messages, no taglines, no secondary labels, no explanatory subtitles. If a screen needs them to make sense, fix the layout.
- Kid-facing screens (block, challenge, pending, overlays): calm, short, readable in one glance, English.
- Parent PWA: mobile first, works from the iOS home screen, fast.

## Keep things current

- When you change how to build, test, run or release something, update the matching `AGENTS.md` and Makefile in the same commit.
- When a workflow repeats (you did it twice, or another agent will need it), add a skill in `.claude/skills/<name>/SKILL.md` (short: when to use, exact steps). Update or delete skills that are wrong.
- Record architecture decision changes in `docs/architecture.md` > "Decisions log". Product clarifications go in `docs/spec.md` > "Decisions".

## Safety on the developer Mac

The developer Mac is not a kid Mac.

- Never install the client persistently: no LaunchAgent/LaunchDaemon, no `SMAppService` registration, no login item, no Chrome policy or configuration profile, no native-messaging host, no extension in the developer's Chrome profiles.
- Never block or hide apps of the developer. Dev builds enforce only on test targets (see [macos/AGENTS.md](macos/AGENTS.md)).
- Browser tests use Playwright Chromium or Chrome for Testing with a temporary profile.
- Clean up after tests: stop processes you started, remove temp profiles and dev state (`make -C macos clean-dev-state`).

## Secrets

- Secrets live only in `.env` (repo root, dev) and `deploy/.env` (deploy). Both are gitignored. Template: `deploy/.env.example`.
- Never print, echo, log or commit a key. To check that a variable exists, test it without output (`[ -n "$LLM_API_KEY" ]`).
- The pre-commit hook (`.githooks/`, enabled by `make setup`) refuses env files and the LLM key. Sparkle private key, certificates and notary credentials stay in the Keychain.
