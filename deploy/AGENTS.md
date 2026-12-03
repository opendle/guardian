# deploy/

Owner: server agent. One image: web build stage, then Python runtime serving the API, `web/dist` and `/updates`.

- Build: `make docker` (context = repo root, `deploy/Dockerfile`). Run: `cp deploy/.env.example deploy/.env`, fill it, `make docker-up`. Data: `deploy/data/` (bind mount to `/data`).
- The Dockerfile expects `web/pnpm-lock.yaml`, `server/uv.lock`, `server/openapi.json`, console script `pc-server`, `/healthz`. Keep these names, or update the Dockerfile in the same commit.
- `.dockerignore` (repo root) excludes all env files. Never copy `.env` into the image.
- Reverse proxy needs: pass `X-Forwarded-*`, no buffering on SSE (`/api/live`, `/api/device/v1/stream`), long read timeout (≥ 90 s) on those routes.
