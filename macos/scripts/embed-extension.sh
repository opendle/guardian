#!/bin/sh
# Xcode build phase: copy the built extension (../extension/dist) into Contents/Resources/ChromeExtension.
# A missing build is not an error: the app then has no bundled extension.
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
