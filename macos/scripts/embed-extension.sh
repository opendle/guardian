#!/bin/sh
# Xcode build phase: copy the built extension (../extension/dist) into Contents/Resources/ChromeExtension.
# A missing build is not an error: the app then has no bundled extension.
# The bundled manifest gets version <MARKETING_VERSION>.<CURRENT_PROJECT_VERSION>: each app release
# ships a new extension version, so kid Macs copy and reload it.
set -eu
src="${SRCROOT}/../extension/dist"
dest="${TARGET_BUILD_DIR}/${UNLOCALIZED_RESOURCES_FOLDER_PATH}/ChromeExtension"
rm -rf "$dest"
if [ ! -f "$src/manifest.json" ]; then
  echo "warning: no extension build at $src (run make -C ../extension build); the app ships without the extension"
  exit 0
fi
mkdir -p "$dest"
rsync -a --delete --exclude config.json --exclude '*.map' "$src/" "$dest/"

version="${MARKETING_VERSION}.${CURRENT_PROJECT_VERSION}"
# Chrome: 1 to 4 integers (0-65535), no leading zeros.
if ! echo "$version" | grep -Eq '^(0|[1-9][0-9]{0,4})(\.(0|[1-9][0-9]{0,4})){0,3}$'; then
  echo "error: extension version $version is not a valid Chrome version (MARKETING_VERSION has at most 3 parts)"
  exit 1
fi
manifest="$dest/manifest.json"
sed -E "s/^(  \"version\": )\"[^\"]*\"/\1\"$version\"/" "$manifest" >"$manifest.tmp"
mv "$manifest.tmp" "$manifest"
if ! grep -q "^  \"version\": \"$version\"," "$manifest"; then
  echo "error: could not set version $version in $manifest"
  exit 1
fi
