#!/bin/bash
# Builds, signs, notarizes and publishes a Mac app release with a Sparkle appcast.
#
# Env:
#   RELEASE_DEST       required. Local dir or rsync target, e.g. server:/srv/pc/data/updates/macos
#   VERSION            marketing version (default: MARKETING_VERSION in Config/Base.xcconfig)
#   SIGN_IDENTITY      codesign identity (default: the first "Developer ID Application")
#   ALLOW_DEV_SIGNING  1 = use "Apple Development" when there is no Developer ID (no notarization)
#   SKIP_NOTARIZE      1 = sign with Developer ID, do not notarize (first install before Apple accepts).
#                      Kid Macs need the quarantine flag removed once. A later notarized release updates it.
#   NOTARY_PROFILE     notarytool keychain profile (default: parental-control-notary)
#   SPARKLE_KEY_FILE   EdDSA private key file instead of the login Keychain item (CI, tests)
#   DOWNLOAD_PREFIX    absolute URL prefix for the zip, e.g. https://pc.example.com/updates/macos/
#                      (default: relative URLs, resolved against the appcast URL)
#   NOTARY_TIMEOUT     max wait for Apple (default: 1h). On timeout the build is kept.
#   RESUME             1 = do not build again: wait for the kept submission, then staple and publish
#   EXTENSION_DEST     where the signed .crx goes (default: RELEASE_DEST with /macos replaced by /chrome).
#                      The server publishes it for the Chrome force-install policy. Key: Keychain item
#                      parental-control.extension-key (docs/extension-protocol.md). No key: no .crx.
#   Chrome Web Store: with a Keychain item guardian.cws-service-account (base64 of the service account
#   JSON key) and IDs in extension/store.json, the release uploads the extension and submits it for review.
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT=$(pwd)
BUILD="$ROOT/build"
OUT="$BUILD/release"
PACKAGES="$BUILD/SourcePackages"
DERIVED="$BUILD/DerivedData-release"
NOTARY_PROFILE=${NOTARY_PROFILE:-parental-control-notary}

fail() { echo "release: $*" >&2; exit 1; }
step() { echo "==> $*"; }

[ -n "${RELEASE_DEST:-}" ] || fail "set RELEASE_DEST (local dir or rsync target)."
command -v xcodegen >/dev/null || fail "xcodegen missing: brew install xcodegen"

# 1. Signing identity.
identities=$(security find-identity -v -p codesigning)
pick() { echo "$identities" | grep "\"$1" | head -1 | awk '{print $2}'; }
NOTARIZE=1
if [ -n "${SIGN_IDENTITY:-}" ]; then
  IDENTITY=$SIGN_IDENTITY
  case $SIGN_IDENTITY in *"Developer ID Application"*) ;; *) NOTARIZE=0 ;; esac
elif IDENTITY=$(pick "Developer ID Application") && [ -n "$IDENTITY" ]; then
  :
elif [ "${ALLOW_DEV_SIGNING:-0}" = 1 ] && IDENTITY=$(pick "Apple Development") && [ -n "$IDENTITY" ]; then
  NOTARIZE=0
  echo "release: WARNING: no Developer ID Application certificate. Signing with Apple Development, no notarization." >&2
  echo "release: on the kid Mac, remove the quarantine flag once: xattr -dr com.apple.quarantine '/Applications/Guardian.app'" >&2
else
  fail "no \"Developer ID Application\" certificate in the Keychain.
  Create it at developer.apple.com > Certificates (Developer ID Application), install it, then run again.
  To release without notarization, run with ALLOW_DEV_SIGNING=1."
fi
if [ "${SKIP_NOTARIZE:-0}" = 1 ]; then
  NOTARIZE=0
  echo "release: WARNING: no notarization. On the kid Mac, remove the quarantine flag once: xattr -dr com.apple.quarantine '/Applications/Guardian.app'" >&2
fi
if [ $NOTARIZE = 1 ] && ! xcrun notarytool history --keychain-profile "$NOTARY_PROFILE" >/dev/null 2>&1; then
  fail "no notarytool profile \"$NOTARY_PROFILE\". Create it once:
  xcrun notarytool store-credentials $NOTARY_PROFILE --apple-id <apple-id> --team-id <team-id>"
fi

# 2. Sparkle tools and EdDSA key.
xcodegen generate --quiet
xcodebuild -project ParentalControl.xcodeproj -scheme ParentalControl -clonedSourcePackagesDirPath "$PACKAGES" \
  -resolvePackageDependencies -quiet
SPARKLE_BIN="$PACKAGES/artifacts/sparkle/Sparkle/bin"
[ -x "$SPARKLE_BIN/generate_appcast" ] || fail "Sparkle tools not found in $SPARKLE_BIN"
if [ -n "${SPARKLE_KEY_FILE:-}" ]; then
  KEY_ARGS=(--ed-key-file "$SPARKLE_KEY_FILE")
  PUBLIC_KEY=$(swift "$ROOT/scripts/sparkle-public-key.swift" "$SPARKLE_KEY_FILE")
else
  KEY_ARGS=()
  PUBLIC_KEY=$("$SPARKLE_BIN/generate_keys" -p 2>/dev/null) ||
    fail "no Sparkle EdDSA key in the login Keychain. Create it once: make -C macos sparkle-keys"
fi
[ -n "$PUBLIC_KEY" ] || fail "empty Sparkle public key"

PENDING="$OUT/pending.env"
if [ "${RESUME:-0}" = 1 ]; then
  [ -f "$PENDING" ] || fail "nothing to resume: $PENDING is missing."
  # shellcheck disable=SC1090
  . "$PENDING"
  APP="$DERIVED/Build/Products/Release/Guardian.app"
  ZIP="$OUT/Guardian-$VERSION-$BUILD_NUMBER.zip"
  [ -d "$APP" ] && [ -f "$ZIP" ] || fail "kept build is missing. Run a full release."
  step "resume $VERSION ($BUILD_NUMBER), submission $SUBMISSION_ID"
else
# 3. Extension (optional).
make -C "$ROOT/../extension" build || echo "release: WARNING: extension build failed; the app ships the last dist/ or none." >&2
[ -f "$ROOT/../extension/dist/manifest.json" ] || echo "release: WARNING: no extension in this release." >&2

# 4. Build.
VERSION=${VERSION:-$(sed -n 's/^MARKETING_VERSION = //p' Config/Base.xcconfig)}
BUILD_NUMBER=$(git rev-list --count HEAD)
step "build $VERSION ($BUILD_NUMBER)"
rm -rf "$DERIVED" "$OUT"
mkdir -p "$OUT"
xcodebuild -project ParentalControl.xcodeproj -scheme ParentalControl -configuration Release \
  -derivedDataPath "$DERIVED" -clonedSourcePackagesDirPath "$PACKAGES" -destination 'generic/platform=macOS' \
  MARKETING_VERSION="$VERSION" CURRENT_PROJECT_VERSION="$BUILD_NUMBER" SPARKLE_PUBLIC_ED_KEY="$PUBLIC_KEY" \
  CODE_SIGN_STYLE=Manual CODE_SIGN_IDENTITY="$IDENTITY" OTHER_CODE_SIGN_FLAGS="--timestamp" \
  ENABLE_HARDENED_RUNTIME=YES -quiet build
APP="$DERIVED/Build/Products/Release/Guardian.app"
[ -d "$APP" ] || fail "build output missing: $APP"

# 5. Sign inside out (Sparkle helpers need our identity and the hardened runtime for notarization).
step "sign with $(echo "$identities" | grep "$IDENTITY" | head -1 | sed 's/.*"\(.*\)"/\1/')"
sign() { codesign --force --timestamp --options runtime --sign "$IDENTITY" "$@"; }
SP="$APP/Contents/Frameworks/Sparkle.framework/Versions/B"
sign "$SP/XPCServices/Installer.xpc"
sign --preserve-metadata=entitlements "$SP/XPCServices/Downloader.xpc"
sign "$SP/Autoupdate"
sign "$SP/Updater.app"
sign "$APP/Contents/Frameworks/Sparkle.framework"
sign "$APP/Contents/Frameworks/PCKit.framework"
sign --entitlements ParentalControl/ParentalControl.entitlements "$APP"
codesign --verify --deep --strict "$APP"

ZIP="$OUT/Guardian-$VERSION-$BUILD_NUMBER.zip"
ditto -c -k --sequesterRsrc --keepParent "$APP" "$ZIP"

# Signed .crx of the bundled extension (same version as in the app).
EXT_DIR="$APP/Contents/Resources/ChromeExtension"
if [ -f "$EXT_DIR/manifest.json" ] && security find-generic-password -s parental-control.extension-key >/dev/null 2>&1; then
  step "pack extension"
  KEY_PEM=$(mktemp)
  (umask 077 && security find-generic-password -s parental-control.extension-key -w | xxd -r -p >"$KEY_PEM")
  node "$ROOT/../extension/scripts/pack-crx.mjs" "$EXT_DIR" "$KEY_PEM" "$OUT/Guardian-$VERSION.$BUILD_NUMBER.crx" ||
    { rm -f "$KEY_PEM"; fail "pack-crx failed."; }
  rm -f "$KEY_PEM"
fi
if [ -f "$EXT_DIR/manifest.json" ]; then
  node "$ROOT/../extension/scripts/store-zip.mjs" "$VERSION.$BUILD_NUMBER" "$EXT_DIR" "$OUT/guardian-store-$VERSION.$BUILD_NUMBER.zip" >/dev/null
else
  echo "release: WARNING: no bundled extension in this release." >&2
fi
fi

# 6. Notarize.
if [ $NOTARIZE = 1 ]; then
  if [ -z "${SUBMISSION_ID:-}" ]; then
    step "notarize"
    SUBMISSION_ID=$(xcrun notarytool submit "$ZIP" --keychain-profile "$NOTARY_PROFILE" --output-format json |
      python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])') || fail "notarytool submit failed."
    printf 'VERSION=%s\nBUILD_NUMBER=%s\nSUBMISSION_ID=%s\n' "$VERSION" "$BUILD_NUMBER" "$SUBMISSION_ID" >"$PENDING"
  fi
  if ! xcrun notarytool wait "$SUBMISSION_ID" --keychain-profile "$NOTARY_PROFILE" --timeout "${NOTARY_TIMEOUT:-1h}"; then
    fail "notarization of $SUBMISSION_ID is not complete. The build is kept. Later, run: RELEASE_DEST=... RESUME=1 make -C macos release"
  fi
  status=$(xcrun notarytool info "$SUBMISSION_ID" --keychain-profile "$NOTARY_PROFILE" --output-format json |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])')
  if [ "$status" != Accepted ]; then
    xcrun notarytool log "$SUBMISSION_ID" --keychain-profile "$NOTARY_PROFILE" >&2 || true
    rm -f "$PENDING"
    fail "notarization status: $status."
  fi
  rm -f "$PENDING"
  xcrun stapler staple "$APP"
  rm "$ZIP"
  ditto -c -k --sequesterRsrc --keepParent "$APP" "$ZIP"
fi

# 7. Appcast: keep older entries from the destination when it is a local dir.
step "appcast"
STAGE="$OUT/updates"
mkdir -p "$STAGE"
case $RELEASE_DEST in
  *:*) rsync -a "$RELEASE_DEST/appcast.xml" "$STAGE/" 2>/dev/null || true ;;
  *) [ -f "$RELEASE_DEST/appcast.xml" ] && cp "$RELEASE_DEST/appcast.xml" "$STAGE/" ;;
esac
cp "$ZIP" "$STAGE/"
PREFIX_ARGS=()
[ -n "${DOWNLOAD_PREFIX:-}" ] && PREFIX_ARGS=(--download-url-prefix "$DOWNLOAD_PREFIX")
"$SPARKLE_BIN/generate_appcast" ${KEY_ARGS[@]+"${KEY_ARGS[@]}"} ${PREFIX_ARGS[@]+"${PREFIX_ARGS[@]}"} \
  --maximum-versions 5 "$STAGE"

# 8. Publish.
step "publish to $RELEASE_DEST"
case $RELEASE_DEST in
  *:*) rsync -a "$STAGE/appcast.xml" "$ZIP" "$RELEASE_DEST/" ;;
  *) mkdir -p "$RELEASE_DEST" && cp "$STAGE/appcast.xml" "$ZIP" "$RELEASE_DEST/" ;;
esac
CRX="$OUT/Guardian-$VERSION.$BUILD_NUMBER.crx"
if [ -f "$CRX" ]; then
  case $RELEASE_DEST in */macos) EXTENSION_DEST=${EXTENSION_DEST:-${RELEASE_DEST%/macos}/chrome} ;; esac
  if [ -n "${EXTENSION_DEST:-}" ]; then
    step "publish extension to $EXTENSION_DEST"
    case $EXTENSION_DEST in
      *:*) ssh "${EXTENSION_DEST%%:*}" mkdir -p "${EXTENSION_DEST#*:}" && rsync -a "$CRX" "$EXTENSION_DEST/" ;;
      *) mkdir -p "$EXTENSION_DEST" && cp "$CRX" "$EXTENSION_DEST/" ;;
    esac
  else
    echo "release: WARNING: set EXTENSION_DEST to publish $CRX." >&2
  fi
fi
STORE_ZIP="$OUT/guardian-store-$VERSION.$BUILD_NUMBER.zip"
if [ -f "$STORE_ZIP" ] && security find-generic-password -s guardian.cws-service-account >/dev/null 2>&1; then
  step "submit extension to the Chrome Web Store"
  CWS_SERVICE_ACCOUNT_JSON=$(security find-generic-password -s guardian.cws-service-account -w | base64 -d) \
    node "$ROOT/../extension/scripts/cws-publish.mjs" "$STORE_ZIP" ||
    echo "release: WARNING: Chrome Web Store submit failed. Retry: node extension/scripts/cws-publish.mjs $STORE_ZIP" >&2
else
  echo "release: no Chrome Web Store credentials: extension not submitted." >&2
fi
echo "release: $VERSION ($BUILD_NUMBER) published. Notarized: $([ $NOTARIZE = 1 ] && echo yes || echo no)."
