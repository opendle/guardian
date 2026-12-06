#!/bin/sh
# Xcode build phase: copy the built Safari extension (../extension/dist-safari) into the appex root.
# A missing build is not an error: the extension ships without web assets until built.
# Stamps <MARKETING_VERSION>.<CURRENT_PROJECT_VERSION> into manifest.json.
set -eu
src="${SRCROOT}/../extension/dist-safari"
dest="${TARGET_BUILD_DIR}/${UNLOCALIZED_RESOURCES_FOLDER_PATH}"
if [ ! -f "$src/manifest.json" ]; then
  echo "warning: no Safari extension build at $src (run make -C ../extension build-safari)"
  exit 0
fi
mkdir -p "$dest"
rsync -a --exclude config.json --exclude '*.map' "$src/" "$dest/"

version="${MARKETING_VERSION}.${CURRENT_PROJECT_VERSION}"
if ! echo "$version" | grep -Eq '^(0|[1-9][0-9]{0,4})(\.(0|[1-9][0-9]{0,4})){0,3}$'; then
  echo "error: extension version $version is not a valid WebExtension version"
  exit 1
fi
manifest="$dest/manifest.json"
sed -E "s/^(  \"version\": )\"[^\"]*\"/\1\"$version\"/" "$manifest" >"$manifest.tmp"
mv "$manifest.tmp" "$manifest"
if ! grep -q "^  \"version\": \"$version\"," "$manifest"; then
  echo "error: could not set version $version in $manifest"
  exit 1
fi
