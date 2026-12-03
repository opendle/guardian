---
name: parent-api-change
description: Change the parent API (/api, used by web/) and keep web types in sync. Use when the server agent changes a parent endpoint, or the web agent needs a new one.
---

# Parent API change

Source of truth: FastAPI models in `server/`. Snapshot: `server/openapi.json`. Web types: `web/src/api/schema.d.ts` (generated).

Server agent:
1. Change the endpoint and its Pydantic models. Add tests.
2. `make -C server openapi` (writes `server/openapi.json`).
3. Commit server code and `server/openapi.json` together.

Web agent:
1. `make -C web api-types`, then fix type errors (`make -C web lint`).
2. Commit `web/` only.
3. Need a new or changed endpoint: do not edit `server/`. Write the request (path, method, fields) in your final report.
