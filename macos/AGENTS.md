# macos/

Owner: mac agent. Menu-bar agent app. Contracts: [device protocol](../docs/device-protocol.md) (client side), [extension protocol](../docs/extension-protocol.md) (server side of the WebSocket). Behavior: [architecture](../docs/architecture.md) > Mac app, Updates.

## Stack

Swift 6, SwiftUI, AppKit where needed, Network.framework (localhost WebSocket), Sparkle 2 (Swift Package). Project as text: `project.yml` (XcodeGen, `brew install xcodegen`). The generated `.xcodeproj` and `build/` are gitignored. The Makefile regenerates the project before each build and test (cached, fast).

## Layout

| Path | What |
|---|---|
| `PCKit/` | Framework, no UI: protocol models (`Protocol/`), decision cache and service (monotonic clock: Mac clock changes do not move expiry), stop reason hint, sleep hold, segments (on-screen and `background` media), browser rules (`is_browser`, Chrome web apps), terminal commands (`TerminalCommands`: watched CLIs under the frontmost terminal, `sysctl` process table), media assertions, idle rules, outbox, extension hub and installer (`Core/`), API client, SSE stream, WebSocket server (`Network/`). Unit tested. |
| `ParentalControl/App/` | `AppController` (entry, single instance, signals, pairing), `Agent` (runtime: tick, enforcement, uploads, stream, extension health), `AppEnvironment` (dev/prod IDs, paths, enforcement filter). |
| `ParentalControl/Services/` | `SystemMonitor` (frontmost app, lock/sleep, idle, media assertions, windows; holds system sleep up to 2 s to send `sleep`), `Lifecycle` (running marker), `PairingStore` (Keychain), `Updater` (Sparkle), `LaunchAgent`. |
| `ParentalControl/UI/` | Overlays (block, challenge, pending, extension missing), setup window (pairing, Chrome step), menu bar. |
| `PCKitTests/` | XCTest: contracts (`../contracts/`), cache, segments, idle, outbox, terminal commands (fake process table), SSE, API client (URLProtocol mock server), decision service, WebSocket server end to end. |
| `scripts/` | `release.sh`, `embed-extension.sh` (build phase: embeds `../extension/dist`, sets its version to `<MARKETING_VERSION>.<CURRENT_PROJECT_VERSION>`), `make-icon.swift`, `sparkle-public-key.swift`. |

## Targets and IDs

| | Prod | Dev |
|---|---|---|
| Configuration | Release | Debug |
| Bundle ID | `io.github.tubededentifrice.ParentalControl` | `io.github.tubededentifrice.ParentalControl.dev` |
| Name | Guardian | Guardian Dev |
| Executable (an ID: launchd job path, `pgrep -x`) | Parental Control | Parental Control Dev |
| Localhost port | 47800 | 47801 |
| Extension origin | Web Store `pdpmlknfdjomcnfcjofgmcblfipjiado` and unpacked `bmelmhjknkcpdfhhpjhdmdpbjmjogcag` only | any `chrome-extension://` |
| LaunchAgent | yes (`SMAppService`, KeepAlive) | never (code is compiled out) |
| Sparkle | yes, when `SUPublicEDKey` is set | never |
| Enforcement | all subjects | only `PC_DEV_ENFORCE` bundle IDs (default `com.apple.TextEdit`; env or build setting) and Chrome for Testing (and its web apps) |
| Terminal command scan | all terminal apps | only terminal apps in `PC_DEV_ENFORCE` (for example `PC_DEV_ENFORCE=com.apple.Terminal`) |

Dev builds check and record all apps (against the paired dev server) but show overlays only for the enforced IDs. "Open Extensions" opens Chrome for Testing only, never the developer's Chrome.

State (per bundle ID): `~/Library/Application Support/<bundle_id>/` (`config.json`, `decisions.json`, `outbox.json`, `running.json`, `last-run.json`, `ChromeExtension/`), defaults domain `<bundle_id>`. Device token: Release in the Keychain (generic password, service `<bundle_id>`, account `device_token`); Debug in `device-token` (0600) in Application Support, because ad-hoc signatures change on each build and the Keychain would ask for access every time.

Signing: Debug signs ad hoc. Optional overrides: copy `Config/Local.xcconfig.example` to `Config/Local.xcconfig` (gitignored).

## Commands (keep `Makefile` in sync)

| Target | Does |
|---|---|
| `make setup` | check xcodegen, `make gen` |
| `make gen` | `xcodegen generate` |
| `make dev` (= `run-dev`) | build Debug and run it in the foreground (no LaunchAgent). Logs go to stderr. Ctrl-C sends `stopping`. Skill `macos-dev-run`. |
| `make snapshots` | render every overlay and setup screen to PNG in `build/snapshots/` (no window on screen) |
| `make test` | `xcodebuild test` (unit + contract + localhost WebSocket tests, about 5 s) |
| `make lint` / `make fmt` | `swift format` with `.swift-format` |
| `make build` | build the extension (`make -C ../extension build`, failure tolerated), embed `../extension/dist`, build Release. Never run the Release app on the developer Mac. |
| `make bump` | bump `MARKETING_VERSION` in `Config/Base.xcconfig` (`BUMP=patch\|minor\|major\|X.Y.Z`, default `patch`) |
| `make release` | `scripts/release.sh`: auto-bumps patch version when current version is already released (`BUMP=minor\|major\|none`, or `VERSION=X.Y.Z`), builds, signs, notarizes, zips, appcast → GitHub release `mac-<version>-<build>` (all servers proxy it), or `RELEASE_DEST` for an own feed. `RESUME=1` continues after a notarization timeout without a new build. Skill `macos-release`. |
| `make sparkle-keys` | one time on the parent Mac: create the Sparkle EdDSA key in the login Keychain |
| `make clean-dev-state` | quit the dev app, delete dev Application Support, defaults and Keychain item |

## Rules

- Follow root AGENTS.md > Safety. Never register the LaunchAgent, never install the Chrome profile or the extension into the developer's Chrome. Never run a Release build here. Run `make clean-dev-state` after manual tests.
- Window titles need Accessibility. The menu shows "Allow Window Titles…" only while it is not granted.
- Sparkle EdDSA private key: login Keychain only (`make sparkle-keys`). `release.sh` reads the public key with `generate_keys -p` and sets `SUPublicEDKey`.
- Releases need a Developer ID Application certificate and a `notarytool` profile (see skill `macos-release`). Without them, `ALLOW_DEV_SIGNING=1` makes an unnotarized release. `SKIP_NOTARIZE=1` signs with Developer ID and skips notarization.
- Enforcement outside the front app: a blocked app that loses the front is hidden; a blocked app that plays media in the background is asked to quit (`terminate`, at most every 30 s). Both only where `mayEnforce` allows.
- Overlays are `NSPanel`s with `.nonactivatingPanel` above the menu bar: they take keyboard focus but the covered app stays frontmost, so tracking keeps working. Do not activate the app for overlays.
- Kid-facing text: short, calm, English, no helper text. Check UI changes with `make snapshots`.
- Debug-only env: `PC_PAIR_SERVER` + `PC_PAIR_CODE` pair at launch; `PC_SNAPSHOT_DIR` renders snapshots and exits; `PC_DEV_ENFORCE` sets enforced bundle IDs; `PC_DEV_FRONTMOST` (bundle ID) counts that app as frontmost while it runs (full-stack e2e with headless Chrome for Testing).
