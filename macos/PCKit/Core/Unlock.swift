import Foundation

/// Protection is off until the parent unlock expires.
public struct UnlockState: Codable, Sendable, Equatable {
    public var startedAt: Date
    public var until: Date

    public init(startedAt: Date, minutes: Int) {
        self.init(startedAt: startedAt, until: startedAt + TimeInterval(minutes * 60))
    }

    public init(startedAt: Date, until: Date) {
        self.startedAt = startedAt
        self.until = until
    }

    /// `now` comes from `MonotonicClock`, so a clock change in this session does not extend the unlock.
    /// A start in the future means the clock went back (for example across a restart): not active.
    public func isActive(now: Date) -> Bool { now >= startedAt - 60 && now < until }
}

extension String {
    /// Digits only, at most 6.
    public static func normalizedUnlockCode(_ raw: String) -> String { String(raw.filter(\.isNumber).prefix(6)) }

    /// `123 456` for display.
    public static func displayUnlockCode(_ raw: String) -> String {
        let n = normalizedUnlockCode(raw)
        return n.count > 3 ? "\(n.prefix(3)) \(n.dropFirst(3))" : n
    }
}
