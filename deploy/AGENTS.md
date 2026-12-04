# deploy/

Owner: server agent. One image: web build stage, then Python runtime serving the API, `web/dist` and `/updates`.

- Build: `make docker` (context = repo root, `deploy/Dockerfile`). Run: `cp deploy/.env.example deploy/.env`, fill it, `make docker-up`. Data: `deploy/data/` (bind mount to `/data`).
- The web stage runs `pnpm install --frozen-lockfile` (needs `web/package.json`, `web/pnpm-lock.yaml`), then `pnpm build` (type check + Vite) to `web/dist`. API types come from the committed `web/src/api/schema.d.ts`. The runtime needs `server/uv.lock`, `alembic.ini`, `migrations/`, `src/`, console script `pc-server`, `/healthz`. Keep these names, or update the Dockerfile in the same commit.
- First adult: `docker compose -f deploy/docker-compose.yml exec parental-control pc-admin invite --name Vincent`. Other commands: server/AGENTS.md > Admin.
- Smoke test after a Dockerfile change: `make docker`; `docker run -d --name pc-smoke -p 18787:8787 -e PUBLIC_URL=https://pc.example.org parental-control:dev`; `curl localhost:18787/healthz`; `curl -s localhost:18787/kids/x | grep -c 'id="root"'` (SPA deep link fallback); `curl -s -D - -o /dev/null localhost:18787/sw.js`; `docker exec pc-smoke pc-admin invite --name Test`; `docker rm -f pc-smoke`.
- Publish: `.github/workflows/image.yml` runs on push to `main` (paths `server/`, `web/`, `deploy/`, `.dockerignore`, the workflow) and on `gh workflow run image.yml`. It builds `linux/amd64` + `linux/arm64` (the web stage runs once, on `$BUILDPLATFORM`) and pushes `ghcr.io/tubededentifrice/parental-control:latest` and `:sha-<short>`, with OCI labels, `type=gha` cache, `GITHUB_TOKEN`. Watch: `gh run watch`. Upgrade a host: `docker pull` the tag, then recreate the container (Unraid: Check for Updates). Parent steps: docs/guide/server.md and docs/guide/operations.md.
- The image must hold no secret: after a Dockerfile or `.dockerignore` change, `docker save` the image and grep its layers for `.env`, private keys and `sk-` keys.
- `.dockerignore` (repo root) excludes all env files. Never copy `.env` into the image. The image sets `PC_NO_DOTENV=1`.
- Reverse proxy needs: pass `X-Forwarded-*`, no buffering on SSE (`/api/live`, `/api/device/v1/stream`), long read timeout (≥ 90 s) on those routes.
