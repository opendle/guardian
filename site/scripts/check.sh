#!/usr/bin/env bash
# Build the site image, start it, and check the routes, the headers and the guide pages.
set -euo pipefail

site="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
repo="$(dirname "$site")"
image="guardian-site:check"
container="guardian-site-check-$$"

fail() { echo "check: $*" >&2; exit 1; }
cleanup() { docker rm -f "$container" >/dev/null 2>&1 || true; }
trap cleanup EXIT

echo "==> Check that hugo.toml lists each guide page"
listed="$(sed -n 's/^ *guide = \[\(.*\)\]/\1/p' "$site/hugo.toml" | tr -d '" ' | tr ',' '\n' | sort)"
present="$(find "$repo/docs/guide" -name '*.md' ! -name README.md -exec basename {} .md \; | sort)"
[[ "$listed" == "$present" ]] || fail "params.guide in hugo.toml must list each file of docs/guide: ${present//$'\n'/ }"

echo "==> Build the image"
timeout 600 docker build --quiet -f "$site/Dockerfile" --build-arg SITE_VERSION=check -t "$image" "$repo" >/dev/null

echo "==> Start the container"
docker run --detach --name "$container" --read-only --tmpfs /tmp \
  --cap-drop ALL --security-opt no-new-privileges:true \
  --publish 127.0.0.1::8080 "$image" >/dev/null
base="http://$(docker port "$container" 8080/tcp | head -n 1)"
deadline=$((SECONDS + 30))
until curl --silent --fail --max-time 2 "$base/healthz" >/dev/null; do
  ((SECONDS < deadline)) || fail "the container did not start"
  sleep 1
done

status() { curl --silent --output /dev/null --max-time 5 --write-out '%{http_code}' "$base$1"; }
body() { curl --silent --fail --max-time 5 "$base$1"; }

echo "==> Check the routes"
pages=(/docs/)
mds=(/docs/index.md /privacy.md)
for name in $present; do pages+=("/docs/$name/"); mds+=("/docs/$name.md" "/docs/$name/index.md"); done
for path in / /privacy/ /llms.txt /robots.txt /sitemap.xml /favicon.svg /og-image.png "${pages[@]}" "${mds[@]}"; do
  [[ "$(status "$path")" == 200 ]] || fail "$path does not return 200"
done
[[ "$(status /docs)" == 301 ]] || fail "/docs does not redirect to /docs/"
[[ "$(status /missing/)" == 404 ]] || fail "a missing page does not return 404"
[[ "$(status /docs/missing.md)" == 404 ]] || fail "a missing Markdown page does not return 404"
[[ "$(body /healthz)" == *'"version":"check"'* ]] || fail "/healthz does not report the version"
[[ "$(curl --silent --head --max-time 5 "$base/docs/server.md")" == *"text/markdown"* ]] || fail "Markdown pages are not text/markdown"

echo "==> Check the agent pages"
llms="$(body /llms.txt)"
for name in $present; do
  [[ "$llms" == *"/docs/$name.md"* ]] || fail "/llms.txt has no link to /docs/$name.md"
done
for path in "${mds[@]}"; do
  md="$(body "$path")"
  [[ "$md" == "# "* ]] || fail "$path does not start with a title"
  if grep -Eo '\]\([^)]+\)' <<<"$md" | grep -Ev '\]\((https?://|#)' >/dev/null; then
    fail "$path has a relative link: $(grep -Eo '\]\([^)]+\)' <<<"$md" | grep -Ev '\]\((https?://|#)' | head -n 1)"
  fi
done

echo "==> Check the links of the HTML pages"
for path in / "${pages[@]}" /privacy/; do
  while IFS= read -r href; do
    [[ "$(status "$href")" == 200 ]] || fail "$path links to $href, which does not return 200"
  done < <(body "$path" | grep -oE '(href|src|srcset)="?/[^" >]*' | sed -E 's/^(href|src|srcset)="?//' | sed 's/ .*//' | grep -v '^/$' | sort -u)
done

echo "==> Check the headers"
headers="$(curl --silent --head --max-time 5 "$base/")"
[[ "$headers" == *"Content-Security-Policy: default-src 'none'"* ]] || fail "the CSP header is missing"

echo "==> All checks passed"
