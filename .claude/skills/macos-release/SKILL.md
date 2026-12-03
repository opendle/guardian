---
name: macos-release
description: Publish a new Mac app version (with the bundled Chrome extension) through Sparkle. Use when the parent asks for a release, or to set up release signing on the parent Mac.
---

# Release the Mac app

Run on the parent Mac only. Never run the Release app on the developer Mac.

## One-time setup (parent action)

1. Sparkle key: `make -C macos sparkle-keys`. The private key stays in the login Keychain (item "Private key for signing Sparkle updates"). Back it up (`generate_keys -x <file>`, keep the file out of git). Losing it means kids must reinstall by hand.
2. Developer ID Application certificate: developer.apple.com > Certificates > Developer ID Application. Install it in the login Keychain.
3. Notary profile: `xcrun notarytool store-credentials parental-control-notary --apple-id <id> --team-id <team>` (app-specific password).

Without steps 2–3, release with `ALLOW_DEV_SIGNING=1` (Apple Development, no notarization). The first install on a kid Mac then needs `xattr -dr com.apple.quarantine "/Applications/Guardian.app"`. Sparkle updates do not add quarantine.

Developer ID present but Apple has not accepted the first submission yet: release with `SKIP_NOTARIZE=1`. Same quarantine step on the first install. Keep the same Developer ID for the later notarized release: the Keychain item and Sparkle checks then stay valid, and kid Macs update to it with no action.

## Release

1. Bump `MARKETING_VERSION` in `macos/Config/Base.xcconfig` if needed (max 3 parts). The build number is the git commit count. The bundled extension gets version `<MARKETING_VERSION>.<build number>`: do not bump `extension/public/manifest.json`. Commit.
2. `RELEASE_DEST=server:/srv/pc/data/updates/macos make -C macos release` (or a local path, for example `server/.data/updates/macos` in dev).
3. The script builds the extension, builds Release, signs Sparkle helpers and the app, notarizes and staples, zips, runs `generate_appcast` (keeps the 5 last versions), and copies `appcast.xml` + the zip to `RELEASE_DEST`.
4. Notarization waits up to `NOTARY_TIMEOUT` (default `1h`). The first submissions of a new Developer ID can take hours. On timeout the script keeps the build and `macos/build/release/pending.env`. Later, run the same command with `RESUME=1`: it waits for that submission, then staples and publishes. Do not start a full release in between: it deletes the kept build.
5. Chrome Web Store: with the Keychain item `guardian.cws-service-account`, the release uploads the extension and submits it for review (docs/chrome-web-store.md). Without it, the release prints a warning.
6. Check: `curl -s <server>/updates/macos/appcast.xml`. Kid Macs check every hour and install at once; launchd restarts the app (event `stopping` reason `update`).

## First install on a kid Mac

On the kid Mac: `curl -fsSL <server>/install.sh | bash` (page `<server>/install`). Or copy `Guardian.app` to `/Applications` and open it once. It registers the LaunchAgent (approve it in System Settings > General > Login Items if asked) and exits; launchd starts it. Pair, then follow the Chrome step for each Chrome profile.
