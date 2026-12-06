---
name: macos-release
description: Publish a new Mac app version (with the bundled Chrome extension) on GitHub Releases. Every Guardian server proxies its appcast, so all kid Macs update. Use when the parent asks for a release, or to set up release signing on the parent Mac.
---

# Release the Mac app

Run on the parent Mac only (it has the keys). Never run the Release app on the developer Mac.

## One-time setup (parent action)

1. Sparkle key: `make -C macos sparkle-keys`. The private key stays in the login Keychain (item "Private key for signing Sparkle updates"). Back it up (`generate_keys -x <file>`, keep the file out of git). If it is lost, every kid Mac of every family needs a manual reinstall.
2. Developer ID Application certificate: developer.apple.com > Certificates > Developer ID Application. Install it in the login Keychain.
3. Notary profile: `xcrun notarytool store-credentials parental-control-notary --apple-id <id> --team-id <team>` (app-specific password).
4. `gh auth login` with write access to `opendle/guardian`.

## Release

1. Commit and push any `macos/` or `extension/` changes: the script refuses uncommitted changes or an unpushed `HEAD`.
2. `make -C macos release` (auto-bumps patch in `macos/Config/Base.xcconfig` and commits + pushes it when the current `MARKETING_VERSION` already has a GitHub release; use `BUMP=minor`, `BUMP=major`, `BUMP=none`, or `VERSION=X.Y.Z` to override). The build number is the git commit count. The bundled extension gets version `<MARKETING_VERSION>.<build number>`: do not bump `extension/public/manifest.json`.
3. The script builds the extension, builds Release, signs, notarizes and staples, zips, runs `generate_appcast` (keeps the 5 last versions of the previous release appcast), and creates the GitHub release `mac-<version>-<build>` (marked latest) with the zip and `appcast.xml`.
4. Notarization waits up to `NOTARY_TIMEOUT` (default `1h`). On timeout the script keeps the build and `macos/build/release/pending.env`. Later, run `RESUME=1 make -C macos release`. Do not start a full release in between.
5. Chrome Web Store: with the Keychain item `guardian.cws-service-account`, the release uploads the extension and submits it for review (docs/chrome-web-store.md).
6. Check: `curl -sL https://github.com/opendle/guardian/releases/latest/download/appcast.xml`, then `curl -s <server>/updates/macos/appcast.xml` (the server cache lasts 5 minutes). Kid Macs check every hour and install at once.

Own feed (fork, test build): `RELEASE_DEST=<dir or ssh target>/updates/macos make -C macos release` writes the appcast and zip there. A server with `$DATA_DIR/updates/macos/appcast.xml` uses that file, not GitHub. Delete it to go back to the official feed.

## First install on a kid Mac

On the kid Mac: `curl -fsSL <server>/install.sh | bash` (page `<server>/install`). Approve the login item if asked. Pair, then install the Chrome profile (docs/guide/kid-mac.md).
