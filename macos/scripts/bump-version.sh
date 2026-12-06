#!/bin/bash
# Bumps MARKETING_VERSION in macos/Config/Base.xcconfig and prints the new version.
# Usage: scripts/bump-version.sh [patch|minor|major|<X.Y.Z>]
set -euo pipefail

cd "$(dirname "$0")/.."
FILE="${XCCONFIG_FILE:-Config/Base.xcconfig}"
MODE="${1:-patch}"

[ -f "$FILE" ] || { echo "bump-version: missing $FILE" >&2; exit 1; }
CURRENT=$(sed -n 's/^MARKETING_VERSION = //p' "$FILE" | head -1 | tr -d '[:space:]')
[[ "$CURRENT" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || {
  echo "bump-version: unsupported MARKETING_VERSION '$CURRENT' in $FILE" >&2
  exit 1
}

IFS='.' read -r MAJOR MINOR PATCH <<<"$CURRENT"
PATCH=${PATCH:-0}

case "$MODE" in
  patch) NEXT="$MAJOR.$MINOR.$((PATCH + 1))" ;;
  minor) NEXT="$MAJOR.$((MINOR + 1)).0" ;;
  major) NEXT="$((MAJOR + 1)).0.0" ;;
  *)
    [[ "$MODE" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || {
      echo "bump-version: expected patch, minor, major, or X.Y.Z (got '$MODE')" >&2
      exit 1
    }
    NEXT="$MODE"
    ;;
esac

if [ "$NEXT" != "$CURRENT" ]; then
  TMP=$(mktemp)
  trap 'rm -f "$TMP"' EXIT
  awk -v next_ver="$NEXT" '
    /^MARKETING_VERSION = / { print "MARKETING_VERSION = " next_ver; changed = 1; next }
    { print }
    END { if (!changed) exit 2 }
  ' "$FILE" >"$TMP"
  mv "$TMP" "$FILE"
fi

echo "$NEXT"
