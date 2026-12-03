import Foundation

/// `extension_missing` detection (extension protocol > Failure rules): Chrome is frontmost with a
/// window, and no extension instance reported a focused window for `extension_missing_seconds`.
public struct ExtensionHealth: Sendable, Equatable {
    public enum Change: Sendable, Equatable {
        /// Send `extension_missing {since}`.
        case missing(since: Date)
        /// Send `extension_ok {version}`.
        case ok
    }

    public private(set) var missingSince: Date?
    private var chromeFrontSince: Date?

    public init() {}

    public var isMissing: Bool { missingSince != nil }

    /// - Parameters:
    ///   - chromeWatched: Chrome is frontmost, has a window, and may be enforced.
    ///   - lastFocusedReport: last time an instance reported `window_focused: true`.
    public mutating func update(
        chromeWatched: Bool, lastFocusedReport: Date?, now: Date, threshold: TimeInterval
    ) -> Change? {
        if chromeWatched {
            if chromeFrontSince == nil { chromeFrontSince = now }
        } else {
            chromeFrontSince = nil
        }
        if let since = missingSince {
            guard let lastFocusedReport, lastFocusedReport > since else { return nil }
            missingSince = nil
            return .ok
        }
        guard let front = chromeFrontSince else { return nil }
        let start = max(front, lastFocusedReport ?? .distantPast)
        guard now.timeIntervalSince(start) >= threshold else { return nil }
        missingSince = now
        return .missing(since: start)
    }
}
