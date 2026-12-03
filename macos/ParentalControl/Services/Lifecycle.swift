import AppKit
import PCKit

/// Running marker and previous-run facts for the `started` event (device protocol > Events).
@MainActor
final class Lifecycle {
    struct Marker: Codable {
        var sessionID: String
        var lastAliveAt: Date
    }

    let sessionID = UUID().uuidString.lowercased()
    let previousRun: StartedData.PreviousRun
    let bootTime = SystemMonitor.bootTime
    private let marker: JSONFileStore<Marker>
    private let lastRun: JSONFileStore<Marker>

    init(env: AppEnvironment) {
        marker = JSONFileStore(url: env.file("running.json"))
        lastRun = JSONFileStore(url: env.file("last-run.json"))
        if let m = marker.load() {
            previousRun = .init(sessionID: m.sessionID, lastAliveAt: m.lastAliveAt, cleanExit: false)
        } else if let l = lastRun.load() {
            previousRun = .init(sessionID: l.sessionID, lastAliveAt: l.lastAliveAt, cleanExit: true)
        } else {
            previousRun = .init(sessionID: nil, lastAliveAt: nil, cleanExit: true)
        }
        alive()
    }

    func alive() { marker.save(Marker(sessionID: sessionID, lastAliveAt: Date())) }

    /// After `stopping` was sent or queued.
    func cleanExit() {
        lastRun.save(Marker(sessionID: sessionID, lastAliveAt: Date()))
        marker.delete()
    }

    func startedData(appVersion: String) -> StartedData {
        StartedData(
            clientVersion: appVersion, osVersion: SystemMonitor.osVersion, bootTime: bootTime, previousRun: previousRun)
    }

    /// Reason of the quit Apple event (logout, restart, shutdown), else `quit`.
    static func currentQuitReason() -> StopReason {
        guard let e = NSAppleEventManager.shared().currentAppleEvent,
            let r = e.attributeDescriptor(forKeyword: AEKeyword(kAEQuitReason))?.enumCodeValue
        else { return .quit }
        switch r {
        case OSType(kAELogOut), OSType(kAEReallyLogOut): return .logout
        case OSType(kAEShowRestartDialog), OSType(kAERestart), OSType(kAEShowShutdownDialog), OSType(kAEShutDown):
            return .shutdown
        default: return .quit
        }
    }
}
