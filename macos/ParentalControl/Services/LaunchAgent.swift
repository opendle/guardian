import Foundation
import PCKit
import ServiceManagement

/// KeepAlive LaunchAgent (`Contents/Library/LaunchAgents`). Registered only by release builds.
enum LaunchAgent {
    static let plistName = "io.github.tubededentifrice.ParentalControl.agent.plist"

    /// Set in the agent plist `EnvironmentVariables`.
    nonisolated static var launchedByLaunchd: Bool { ProcessInfo.processInfo.environment["PC_LAUNCHD"] == "1" }

    static var isAllowed: Bool {
        #if DEBUG
            return false
        #else
            return !AppEnvironment.current.isDev
        #endif
    }

    /// Registers the agent. Returns true when launchd runs (or will run) the app, so a copy
    /// opened by hand can exit.
    @discardableResult
    static func register() -> Bool {
        guard isAllowed else { return false }
        let service = SMAppService.agent(plistName: plistName)
        if service.status != .enabled {
            do {
                try service.register()
            } catch {
                Log.error("LaunchAgent register: \(error)")
            }
        }
        switch service.status {
        case .enabled: return true
        case .requiresApproval:
            SMAppService.openSystemSettingsLoginItems()
            return false
        default: return false
        }
    }
}
