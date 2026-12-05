import AppKit
import Foundation
import PCKit
import Sparkle

/// Sparkle 2 auto-update. The feed URL comes from the paired server. Release builds only.
@MainActor
final class Updater: NSObject, SPUUpdaterDelegate {
    private static let officialFeedURL =
        "https://github.com/opendle/guardian/releases/latest/download/appcast.xml"
    private var controller: SPUStandardUpdaterController?
    private var serverURL: URL?
    private var forceRefresh = false
    var willInstall: (() -> Void)?

    static var isAvailable: Bool {
        #if DEBUG
            return false
        #else
            let key = Bundle.main.object(forInfoDictionaryKey: "SUPublicEDKey") as? String ?? ""
            return !AppEnvironment.current.isDev && !key.isEmpty
        #endif
    }

    var canCheckForUpdates: Bool {
        Self.isAvailable && (controller?.updater.canCheckForUpdates ?? true)
    }

    func start(serverURL: URL) {
        self.serverURL = serverURL
        guard Self.isAvailable else { return }
        ensureController()
        controller?.updater.checkForUpdatesInBackground()
    }

    /// Interactive check triggered from the menu bar; bypasses the server's upstream appcast cache.
    func checkForUpdates() {
        guard Self.isAvailable else { return }
        ensureController()
        forceRefresh = true
        NSApp.activate()
        controller?.checkForUpdates(nil)
    }

    private func ensureController() {
        guard controller == nil else { return }
        controller = SPUStandardUpdaterController(
            startingUpdater: true, updaterDelegate: self, userDriverDelegate: nil)
    }

    nonisolated func feedURLString(for updater: SPUUpdater) -> String? {
        MainActor.assumeIsolated {
            let refresh = forceRefresh
            forceRefresh = false
            guard let base = serverURL?.absoluteString else { return Self.officialFeedURL }
            return base + (refresh ? "/updates/macos/appcast.xml?refresh=1" : "/updates/macos/appcast.xml")
        }
    }

    /// Install at once instead of waiting for a quit that never comes (KeepAlive agent).
    nonisolated func updater(
        _ updater: SPUUpdater, willInstallUpdateOnQuit item: SUAppcastItem,
        immediateInstallationBlock: @escaping () -> Void
    ) -> Bool {
        MainActor.assumeIsolated { willInstall?() }
        immediateInstallationBlock()
        return true
    }

    /// launchd restarts the app (KeepAlive); a Sparkle relaunch would start a second copy.
    nonisolated func updaterShouldRelaunchApplication(_ updater: SPUUpdater) -> Bool {
        !LaunchAgent.launchedByLaunchd
    }
}
