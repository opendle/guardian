import Foundation

/// Result of a decision for one subject, as the enforcement code uses it.
public struct Decision: Codable, Sendable, Equatable {
    public var subjectKey: String
    public var value: DecisionValue
    public var source: String
    public var reason: String?
    public var checkID: String?
    public var llmPending: Bool
    /// Auto-created access request ID (when AI review returns `block_ask`).
    public var requestID: String?
    public var requestExpiresAt: Date?
    /// The kid chose "Continue" on this challenge. Valid until the cache entry expires.
    public var continued: Bool

    public init(
        subjectKey: String, value: DecisionValue, source: String, reason: String? = nil, checkID: String? = nil,
        llmPending: Bool = false, requestID: String? = nil, requestExpiresAt: Date? = nil, continued: Bool = false
    ) {
        self.subjectKey = subjectKey
        self.value = value
        self.source = source
        self.reason = reason
        self.checkID = checkID
        self.llmPending = llmPending
        self.requestID = requestID
        self.requestExpiresAt = requestExpiresAt
        self.continued = continued
    }

    public init(_ r: CheckResponse) {
        self.init(
            subjectKey: r.subjectKey, value: r.decision, source: r.source, reason: r.reason, checkID: r.checkID,
            llmPending: r.llmPending, requestID: r.requestID, requestExpiresAt: r.requestExpiresAt)
    }

    public var kidReason: String? {
        guard effective != .allow else { return nil }
        if let text = reason?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty { return text }
        if source == "default" && checkID == nil { return "Guardian could not reach the server." }
        if source == "llm" { return "Guardian could not verify this content." }
        return effective == .block ? "A family rule limits access now." : "A family rule asks you to pause first."
    }

    /// What the kid sees: a continued challenge acts as allow.
    public var effective: DecisionValue { value == .challenge && continued ? .allow : value }
}

/// Exact-key decision cache (device protocol > Check).
public struct DecisionCache: Codable, Sendable, Equatable {
    public struct Entry: Codable, Sendable, Equatable {
        public var decision: Decision
        public var expiresAt: Date
        /// Time of the server answer this entry comes from. Nil for local offline defaults.
        public var serverAt: Date?
    }

    public static let fallbackTTL: TimeInterval = 60

    public private(set) var entries: [String: Entry] = [:]

    public init() {}

    public func fresh(_ key: String, now: Date) -> Decision? {
        guard let e = entries[key], now < e.expiresAt else { return nil }
        return e.decision
    }

    public func expiresAt(_ key: String) -> Date? { entries[key]?.expiresAt }

    @discardableResult
    public mutating func store(_ response: CheckResponse, forKey key: String, now: Date, maxTTL: TimeInterval)
        -> Decision
    {
        let ttl = min(max(response.ttlSeconds, 0), maxTTL)
        var d = Decision(response)
        d.subjectKey = key
        entries[key] = Entry(decision: d, expiresAt: now + ttl, serverAt: now)
        return d
    }

    public mutating func store(_ decision: Decision, forKey key: String, now: Date, ttl: TimeInterval, serverAt: Date?)
    {
        var d = decision
        d.subjectKey = key
        entries[key] = Entry(decision: d, expiresAt: now + ttl, serverAt: serverAt)
    }

    /// Decision to use when the server cannot answer: the last server answer younger than
    /// `staleMax`, else the offline default. Cached for 60 s. Source `default`, no check ID.
    @discardableResult
    public mutating func fallback(
        _ key: String, now: Date, staleMax: TimeInterval, offlineDefault: DecisionValue
    ) -> Decision {
        let previous = entries[key]
        if let previous, previous.decision.source != "grant", let at = previous.serverAt,
            (0..<staleMax).contains(now.timeIntervalSince(at))
        {
            var d = previous.decision
            d.source = "default"
            d.checkID = nil
            d.llmPending = false
            d.requestID = nil
            d.requestExpiresAt = nil
            entries[key] = Entry(decision: d, expiresAt: now + Self.fallbackTTL, serverAt: at)
            return d
        }
        let d = Decision(subjectKey: key, value: offlineDefault, source: "default")
        entries[key] = Entry(decision: d, expiresAt: now + Self.fallbackTTL, serverAt: nil)
        return d
    }

    public mutating func markContinued(_ key: String) {
        entries[key]?.decision.continued = true
    }

    /// Ends freshness but keeps the entry for offline fallback.
    @discardableResult
    public mutating func invalidate(_ keys: [String], now: Date) -> [String] {
        var dropped: [String] = []
        for k in keys where entries[k] != nil {
            if now < entries[k]!.expiresAt { dropped.append(k) }
            entries[k]!.expiresAt = now
            entries[k]!.decision.continued = false
        }
        return dropped
    }

    @discardableResult
    public mutating func invalidateAll(now: Date) -> [String] { invalidate(Array(entries.keys), now: now) }

    /// Drops entries past `staleMax` and entries from the future (the clock was set back).
    public mutating func prune(now: Date, staleMax: TimeInterval) {
        entries = entries.filter { _, e in
            if let at = e.serverAt, at > now { return false }
            return now < e.expiresAt || (e.serverAt.map { now.timeIntervalSince($0) < staleMax } ?? false)
        }
    }

    /// After a load from disk: no entry stays fresh longer than `maxTTL` from now, whatever the
    /// clock did while the app was not running.
    public mutating func capExpiry(now: Date, maxTTL: TimeInterval) {
        for k in entries.keys { entries[k]!.expiresAt = min(entries[k]!.expiresAt, now + maxTTL) }
    }
}
