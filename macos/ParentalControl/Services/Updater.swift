import Foundation
import PCKit
import Sparkle

/// Sparkle 2 auto-update. The feed URL comes from the paired server. Release builds only.
@MainActor
final class Updater: NSObject, SPUUpdaterDelegate {
    private var controller: SPUStandardUpdaterController?
    private var feedURL: String?
    var willInstall: (() -> Void)?

    static var isAvailable: Bool {
        #if DEBUG
            return false
        #else
            let key = Bundle.main.object(forInfoDictionaryKey: "SUPublicEDKey") as? String ?? ""
            return !AppEnvironment.current.isDev && !key.isEmpty
        #endif
    }

    func start(serverURL: URL) {
        feedURL = serverURL.absoluteString + "/updates/macos/appcast.xml"
        guard Self.isAvailable else { return }
        if controller == nil {
            controller = SPUStandardUpdaterController(
                startingUpdater: true, updaterDelegate: self, userDriverDelegate: nil)
        }
        controller?.updater.checkForUpdatesInBackground()
    }

    nonisolated func feedURLString(for updater: SPUUpdater) -> String? {
        MainActor.assumeIsolated { feedURL }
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
