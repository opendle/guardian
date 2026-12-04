# syntax=docker/dockerfile:1
# Build context: the repository root (site/ needs ../docs). Files: Dockerfile.dockerignore.

# Build. Contract: hugo builds site/ with the guide pages from docs/.
FROM ghcr.io/gohugoio/hugo:v0.170.0 AS build
USER root
WORKDIR /src
COPY docs ./docs
COPY site ./site
ARG SITE_VERSION=dev
RUN cd site && hugo --minify --panicOnWarning --cacheDir /tmp/hugo-cache --destination /out \
    && printf '{"status":"ok","version":"%s"}\n' "$SITE_VERSION" > /out/healthz.json

# Serve. Contract: port 8080, GET /healthz returns JSON with version.
FROM nginxinc/nginx-unprivileged:1.31.7-alpine
COPY site/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /out /usr/share/nginx/html
USER 101:101
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
