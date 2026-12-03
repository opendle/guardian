import Foundation
import PCKit
import ServiceManagement

/// KeepAlive LaunchAgent (`Contents/Library/LaunchAgents`). Registered only by release builds.
enum LaunchAgent {
    static let plistName = "io.github.tubededentifrice.ParentalControl.agent.plist"
    static let label = "io.github.tubededentifrice.ParentalControl.agent"

    /// Set in the agent plist `EnvironmentVariables`.
    nonisolated static var launchedByLaunchd: Bool { ProcessInfo.processInfo.environment["PC_LAUNCHD"] == "1" }

    static var isAllowed: Bool {
        #if DEBUG
            return false
        #else
            return !AppEnvironment.current.isDev
        #endif
    }

    /// Registers the agent and starts it now. Returns true when launchd runs the app, so a copy
    /// opened by hand can exit. Call it only when no other instance runs.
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
        case .enabled:
            // "Enabled" does not mean "running": after a reinstall or a clean quit, launchd can keep the
            // job stopped or unloaded. Start it now; if launchd does not know it, register it again.
            if kickstart() { return true }
            Log.info("LaunchAgent: kickstart failed, register again")
            try? service.unregister()
            do {
                try service.register()
            } catch {
                Log.error("LaunchAgent register again: \(error)")
                return false
            }
            return service.status == .enabled && kickstart()
        case .requiresApproval:
            SMAppService.openSystemSettingsLoginItems()
            return false
        default: return false
        }
    }

    private static func kickstart() -> Bool {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        p.arguments = ["kickstart", "gui/\(getuid())/\(label)"]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        do {
            try p.run()
        } catch {
            return false
        }
        p.waitUntilExit()
        return p.terminationStatus == 0
    }
}
