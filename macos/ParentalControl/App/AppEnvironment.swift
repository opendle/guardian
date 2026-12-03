import AppKit
import PCKit

/// Build flavor and paths. Dev builds are safe to run on the developer Mac (macos/AGENTS.md).
struct AppEnvironment {
    static let prodBundleID = "io.github.tubededentifrice.ParentalControl"

    let bundleID: String
    let isDev: Bool
    let appVersion: String
    let buildNumber: String
    let port: UInt16
    let supportDir: URL
    /// Dev builds enforce only these bundle IDs (`PC_DEV_ENFORCE`, comma separated).
    let devEnforce: Set<String>

    /// Chrome flavors watched per page. Never checked as apps.
    static let chromeBundleIDs: Set<String> = ["com.google.Chrome", "com.google.chrome.for.testing"]
    /// Test browsers: dev builds enforce `extension_missing` only on these.
    static let testBrowserBundleIDs: Set<String> = ["com.google.chrome.for.testing"]

    /// System UI: never checked, never recorded.
    static let exemptBundleIDs: Set<String> = [
        "com.apple.loginwindow", "com.apple.ScreenSaver.Engine", "com.apple.dock", "com.apple.SecurityAgent",
        "com.apple.UserNotificationCenter", "com.apple.Spotlight", "com.apple.controlcenter",
        "com.apple.notificationcenterui",
    ]

    static let current = AppEnvironment()

    private init() {
        let info = Bundle.main.infoDictionary ?? [:]
        bundleID = Bundle.main.bundleIdentifier ?? Self.prodBundleID
        isDev = bundleID != Self.prodBundleID
        appVersion = info["CFBundleShortVersionString"] as? String ?? "0.0.0"
        buildNumber = info["CFBundleVersion"] as? String ?? "0"
        port = isDev ? 47801 : 47800
        supportDir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent(bundleID, isDirectory: true)
        let raw = ProcessInfo.processInfo.environment["PC_DEV_ENFORCE"] ?? info["PCDevEnforce"] as? String ?? ""
        devEnforce = Set(
            raw.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty })
    }

    var extensionDir: URL { supportDir.appendingPathComponent("ChromeExtension", isDirectory: true) }
    var bundledExtensionDir: URL? {
        let u = Bundle.main.resourceURL?.appendingPathComponent("ChromeExtension", isDirectory: true)
        return u.flatMap {
            FileManager.default.fileExists(atPath: $0.appendingPathComponent("manifest.json").path) ? $0 : nil
        }
    }
    var channel: String { isDev ? "dev" : "prod" }
    var userAgent: String { APIClient.userAgent(clientVersion: appVersion) }
    var originPolicy: ExtensionServer.OriginPolicy { isDev ? .anyExtension : .exact(ExtensionProtocol.origin) }

    func file(_ name: String) -> URL { supportDir.appendingPathComponent(name) }

    func isExempt(_ bundleID: String) -> Bool {
        bundleID == self.bundleID || Self.exemptBundleIDs.contains(bundleID)
    }

    func isChrome(_ bundleID: String) -> Bool { Self.chromeBundleIDs.contains(bundleID) }

    /// Whether overlays may cover this app.
    func mayEnforce(_ bundleID: String) -> Bool {
        guard isDev else { return true }
        return devEnforce.contains(bundleID) || Self.testBrowserBundleIDs.contains(bundleID)
    }
}
