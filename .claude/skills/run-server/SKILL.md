---
name: run-server
description: Run the backend locally with demo data and a signed-in session, or check that it starts. Use when you need the real server (web UI work, Mac app pairing, API checks).
---

# Run the server

1. `make -C server setup` (once).
2. Optional demo data (2 kids, a week of activity): `make -C server demo`. Fresh start: stop the server, delete `server/.data/`.
3. `make -C server dev` → http://127.0.0.1:8787 (`PUBLIC_URL=http://localhost:5173`, data in `server/.data/`). LLM settings come from the repo-root `.env`.
4. Sign in: `make -C server invite NAME=Vincent` prints `http://localhost:5173/invite/<token>`. Open it through the web dev server (port 5173) so the passkey origin matches.
5. Pair a test device: `POST /api/kids/{id}/devices {"name": "..."}` gives a code. On the Mac app, enter `http://localhost:8787` (or the Vite origin) and the code.
6. Checks: `curl -s localhost:8787/healthz`; API docs at http://127.0.0.1:8787/api/docs; `uv run pc-admin devices` (from `server/`).

Docker: `make docker`, then `cp deploy/.env.example deploy/.env`, fill it, `make docker-up`. Invite: `docker compose -f deploy/docker-compose.yml exec parental-control pc-admin invite --name Vincent`.
