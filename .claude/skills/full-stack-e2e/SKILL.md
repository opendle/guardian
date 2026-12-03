---
name: full-stack-e2e
description: Run the full-stack end-to-end test (Docker image + web UI + dev Mac app + installed Chrome extension) and read its results. Use after a change that crosses components (protocol, pairing, decisions, alerts, timeline), before a release, or to check that the whole product still works.
---

# Full-stack e2e

1. Once: `make -C e2e setup`. The terminal needs Accessibility (it drives the dev app setup window).
2. Run: `make e2e-stack` (about 6 min, builds everything first). With real LLM calls: `E2E_LLM=1 make e2e-stack`. Rerun without builds: `cd e2e && E2E_SKIP_BUILD=1 ./run.sh`. The steps share state: always run all of them.
3. Read the result:
   - `e2e/test-results/shots/*.png`: web UI and kid pages at each step. Open them.
   - `e2e/test-results/mac.log` (dev app `[pc]` log) and `server.log` (container log).
   - Failed step: `pnpm exec playwright show-trace e2e/test-results/<step>/trace.zip`.
4. Fix the component that breaks (follow its AGENTS.md), then rerun. Keep `e2e/tests/stack.spec.ts` current when UI text or flows change.
5. `run.sh` cleans up by itself (container, dev app, `make -C macos clean-dev-state`, temp profiles). If it was killed: `docker rm -f pc-e2e-18790`, `make -C macos clean-dev-state`.
