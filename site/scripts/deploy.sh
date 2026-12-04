#!/usr/bin/env bash
# Deploy the public site to docker03 (https://guardian.opendle.com). See site/AGENTS.md > Deploy.
set -euo pipefail

REGISTRY_IMAGE="${SITE_IMAGE:-registry.opendle.com/guardian-public}"
PLATFORM="${PLATFORM:-linux/amd64}"
HOST="${SITE_HOST:-docker03.opendle.com}"
HEALTH_URL="${SITE_HEALTH_URL:-https://guardian.opendle.com/healthz}"

fail() { echo "deploy: $*" >&2; exit 1; }

site="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
repo="$(dirname "$site")"
ansible_dir="${ANSIBLE_DIR:-$repo/../ansible}"
cd "$repo"

reported_version() {
  curl --silent --fail --max-time 5 "$HEALTH_URL" 2>/dev/null |
    python3 -c 'import json,sys; print(json.load(sys.stdin).get("version", ""))' 2>/dev/null || true
}

# Other agents work in this checkout: only the files in the image must be clean.
[[ -z "$(git status --porcelain -- site docs/guide docs/privacy.md)" ]] || fail "site/ or docs/ has uncommitted changes"
[[ "$(git rev-parse --abbrev-ref HEAD)" == main ]] || fail "the branch is not main"
timeout 60 git fetch --quiet origin main || fail "git fetch failed"
git merge-base --is-ancestor HEAD origin/main || fail "HEAD is not pushed to origin/main"
commit="$(git rev-parse --short=12 HEAD)"

echo "==> Build and push $REGISTRY_IMAGE:$commit"
timeout 900 docker buildx build \
  --platform "$PLATFORM" \
  -f site/Dockerfile \
  --build-arg "SITE_VERSION=$commit" \
  -t "$REGISTRY_IMAGE:$commit" \
  -t "$REGISTRY_IMAGE:latest" \
  --push \
  .

echo "==> Apply the guardian-public role on $HOST"
(
  cd "$ansible_dir"
  timeout 900 ansible-playbook pb/enforce.yml --limit "$HOST" --tags guardian-public \
    -e "guardian_public_image_tag=$commit"
)

echo "==> Wait for $HEALTH_URL"
deadline=$((SECONDS + 120))
version=""
while ((SECONDS < deadline)); do
  version="$(reported_version)"
  [[ "$version" == "$commit" ]] && break
  sleep 3
done
[[ "$version" == "$commit" ]] || fail "$HEALTH_URL reports '${version:-nothing}', not $commit"
echo "guardian.opendle.com runs $version"
