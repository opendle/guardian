# macos/

Owner: mac agent. Menu-bar agent app. Contracts: [device protocol](../docs/device-protocol.md) (client side), [extension protocol](../docs/extension-protocol.md) (server side of the WebSocket). Behavior: [architecture](../docs/architecture.md) > Mac app, Updates.

## Stack

Swift 6, SwiftUI, AppKit where needed, Network.framework (localhost WebSocket), Sparkle 2 (Swift Package). Project as text: `project.yml` (XcodeGen, `brew install xcodegen`). The generated `.xcodeproj` is gitignored: run `make gen` after you change `project.yml` or add files.

## Targets and IDs

| | Prod | Dev |
|---|---|---|
| Configuration | Release | Debug |
| Bundle ID | `io.github.tubededentifrice.ParentalControl` | `io.github.tubededentifrice.ParentalControl.dev` |
| Name | Parental Control | Parental Control Dev |
| Localhost port | 47800 | 47801 |
| LaunchAgent | yes (`SMAppService`, KeepAlive) | never |
| Enforcement | all subjects | only `PC_DEV_ENFORCE` bundle IDs (default `com.apple.TextEdit`) and Chrome for Testing |

Signing settings: `Config/Local.xcconfig` (gitignored; `DEVELOPMENT_TEAM`, `CODE_SIGN_IDENTITY`). Commit `Config/Local.xcconfig.example`.

## Commands (keep `Makefile` in sync)

| Target | Does |
|---|---|
| `make setup` | check xcodegen, `make gen` |
| `make gen` | `xcodegen generate` |
| `make dev` | build Debug and run it in the foreground (no LaunchAgent) |
| `make test` | `xcodebuild test` (unit tests; contract tests decode `../contracts/`) |
| `make lint` | `swift format lint` (or swiftlint if added) |
| `make build` | build extension (`make -C ../extension build`), embed it, build Release |
| `make release` | `scripts/release.sh`: sign, notarize (if Developer ID), zip, appcast → `RELEASE_DEST` |
| `make clean-dev-state` | quit the dev app, delete dev Application Support, defaults and Keychain items |

## Rules

- Follow root AGENTS.md > Safety. Never register the LaunchAgent, never install the Chrome profile or the extension into the developer's Chrome. Run `make clean-dev-state` after manual tests.
- Needs Accessibility permission only if window titles are required; ask for it once, from the menu.
- Sparkle EdDSA private key: Keychain only (`generate_keys`). `SUPublicEDKey` in Info.plist.
- Releases need a Developer ID Application certificate (not created yet; see architecture > Updates).
