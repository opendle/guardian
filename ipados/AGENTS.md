# ipados/

Owner: ipados agent. iPadOS companion app and Safari Web Extension. Contracts: [device protocol](../docs/device-protocol.md), [extension protocol](../docs/extension-protocol.md).

## Stack

Swift 6, SwiftUI, SafariServices (`SFExtensionMessageKey`). Reuses `../macos/PCKit` directly as an iOS framework target with no code duplication. Project as text: `project.yml` (XcodeGen). Generated `.xcodeproj` and `build/` are gitignored.

## Layout

| Path | What |
|---|---|
| `GuardianShared/` | Shared iOS framework for the app, Safari extension, tests, and future Option B extensions: `SharedContainer` (App Group paths, `PairingStore`), `DarwinNotifier`, `NativeBridgeModels`, `SafariRuntime` (decisions, segments, outbox, SSE stream, long-poll push, unlock bypass), `ShieldPolicyStore` (Option B seam). |
| `Guardian/` | iPadOS SwiftUI app: `GuardianApp`, `AppModel`, `RootView` (pairing, protection status, Safari extension setup, unlock/lock, unpair request), `Theme`. |
| `SafariExtension/` | Safari Web Extension host (`SafariWebExtensionHandler`) forwarding `SFExtensionMessageKey` to `SafariRuntime.shared`. Embeds `../extension/dist-safari` at build time. |
| `GuardianSharedTests/` | iPadOS Simulator unit and contract tests (`SharedStoreTests`, `SafariRuntimeTests`, `ContractTests`). |
| `Config/` | `Base.xcconfig`, `Debug.xcconfig`, `Release.xcconfig`, `Local.xcconfig.example` (device signing override). |
| `scripts/` | `embed-extension.sh`: copies `../extension/dist-safari` into the `.appex` bundle root and stamps `<MARKETING_VERSION>.<CURRENT_PROJECT_VERSION>` into `manifest.json`. |

## Targets and IDs

| | Prod (`Release`) | Dev (`Debug`) |
|---|---|---|
| App Bundle ID | `io.github.tubededentifrice.ParentalControl` | `io.github.tubededentifrice.ParentalControl.dev` |
| Safari Extension ID | `io.github.tubededentifrice.ParentalControl.safari` | `io.github.tubededentifrice.ParentalControl.dev.safari` |
| App Group | `group.io.github.tubededentifrice.ParentalControl` | `group.io.github.tubededentifrice.ParentalControl.dev` |
| Token storage | Keychain (`kSecAttrService`) | 0600 file in `SharedContainer` (Debug and Simulator) |

## Commands (keep `Makefile` in sync)

| Target | Does |
|---|---|
| `make setup` | Check XcodeGen and run `make gen`. |
| `make gen` | Generate `Guardian.xcodeproj` from `project.yml`. |
| `make extension` | Build Safari assets (`make -C ../extension build-safari`, failure tolerated). |
| `make test` | Pick an available iPad simulator and run `GuardianSharedTests`. |
| `make lint` / `make fmt` | Run `xcrun swift-format` with `.swift-format`. |
| `make build` | Build Release for `iphonesimulator` (no signing team needed). |
| `make build-device` | Build Release for `iphoneos` (requires `Config/Local.xcconfig`). |
| `make clean` | Delete `build/` and `Guardian.xcodeproj`. |

## Option B extension points

`GuardianShared` prepares the seams for native app shields (`FamilyControls`, `ManagedSettings`, `DeviceActivity`, Shield Configuration, and Shield Action extensions):

- `SharedContainer`: App Group container and `shield-policy.json` shared across all extension targets.
- `ShieldPolicyStore`: persists `ProtectionCapability` (`safari_web`, `native_app_shields`, `apns_push`) and `AppShieldBinding` records with opaque `FamilyActivitySelection` data.
- `DarwinNotifier`: notifies the app and extensions when pairing, unlock, or shield policies change.
