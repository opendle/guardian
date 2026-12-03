# syntax=docker/dockerfile:1
# Build from the repo root: docker build -f deploy/Dockerfile .

FROM node:24-slim AS web
RUN corepack enable
WORKDIR /src/web
COPY web/ ./
COPY server/openapi.json /src/server/openapi.json
# Placeholder page until web/ has a package.json.
RUN if [ -f package.json ]; then \
      pnpm install --frozen-lockfile && pnpm build; \
    else \
      mkdir -p dist && printf '%s\n' '<!doctype html><title>Parental Control</title><p>Web app not built.</p>' > dist/index.html; \
    fi

FROM python:3.13-slim AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PC_NO_DOTENV=1 \
    DATA_DIR=/data \
    WEB_DIST=/app/web \
    PORT=8787
WORKDIR /app
COPY server/pyproject.toml server/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY server/alembic.ini ./
COPY server/migrations ./migrations
COPY server/src ./src
RUN uv sync --frozen --no-dev
COPY --from=web /src/web/dist /app/web
VOLUME /data
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/healthz')"
CMD ["pc-server"]
