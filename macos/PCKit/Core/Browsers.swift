import Foundation

/// Browser rules for app subjects (device protocol > Subject `is_browser`).
public enum Browsers {
    /// Chrome flavors watched per page through the extension. Never checked as apps.
    public static let chromeBundleIDs: Set<String> = ["com.google.Chrome", "com.google.chrome.for.testing"]

    /// Chrome, or a Chrome web app (`com.google.Chrome.app.<id>`): the extension sees their tabs.
    public static func isChrome(_ bundleID: String) -> Bool {
        chromeBundleIDs.contains(bundleID) || chromeBundleIDs.contains { bundleID.hasPrefix($0 + ".app.") }
    }

    /// An app that can open `https:` URLs, or a web-app shell of one (`com.apple.Safari.WebApp.*`,
    /// `com.microsoft.edgemac.app.*`). Never Chrome.
    /// - Parameter httpsHandlers: bundle IDs from `NSWorkspace.urlsForApplications(toOpen:)`.
    public static func isBrowser(_ bundleID: String, httpsHandlers: Set<String>) -> Bool {
        guard !isChrome(bundleID) else { return false }
        return httpsHandlers.contains(bundleID) || httpsHandlers.contains { bundleID.hasPrefix($0 + ".") }
    }
}

/// Processes that play media, from `IOPMCopyAssertionsByProcess`.
public enum MediaAssertions {
    static let displayTypes: Set<String> = ["PreventUserIdleDisplaySleep", "NoDisplaySleepAssertion"]

    /// Owners of a display-sleep assertion (video), and processes that `coreaudiod` plays audio for
    /// (`AssertionOnBehalfOfPID` with resource `audio-out`).
    public static func pids(_ byProcess: [Int32: [[String: Any]]]) -> Set<Int32> {
        var out: Set<Int32> = []
        for (pid, list) in byProcess {
            for a in list {
                if displayTypes.contains(a["AssertType"] as? String ?? "") { out.insert(pid) }
                let resources = a["ResourcesUsed"] as? [String] ?? []
                if resources.contains("audio-out"), let p = (a["AssertionOnBehalfOfPID"] as? NSNumber)?.int32Value {
                    out.insert(p)
                }
            }
        }
        return out
    }
}
