import Foundation

struct TimeoutError: Error {}

/// Runs `op` and fails with `TimeoutError` after `seconds` (total time, not idle time).
func withTimeout<T: Sendable>(_ seconds: TimeInterval, _ op: @escaping @Sendable () async throws -> T) async throws -> T
{
    try await withThrowingTaskGroup(of: T.self) { group in
        group.addTask { try await op() }
        group.addTask {
            try await Task.sleep(for: .seconds(seconds))
            throw TimeoutError()
        }
        defer { group.cancelAll() }
        return try await group.next()!
    }
}

/// Decisions for subjects: cache, coalesced server checks, pending callback, offline fallback.
@MainActor
public final class DecisionService {
    public private(set) var cache: DecisionCache
    public var timing = Timing()
    public var offlineDefault: DecisionValue = .challenge
    public var api: (any DeviceAPI)?
    public var onUnpaired: (() -> Void)?

    private let store: JSONFileStore<DecisionCache>?
    private let clock: () -> Date
    private var inflight: [String: Task<Decision, Never>] = [:]
    /// Bumped on invalidation. A check answer from an older generation is not stored.
    private var generation = 0
    private var keyGeneration: [String: Int] = [:]
    static let maxRechecks = 3

    /// - Parameter clock: monotonic by default (`MonotonicClock`), so clock changes do not move expiry.
    public init(store: JSONFileStore<DecisionCache>?, clock: @escaping () -> Date = MonotonicClock.shared.now) {
        self.store = store
        self.clock = clock
        var c = store?.load() ?? DecisionCache()
        c.prune(now: clock(), staleMax: Timing().staleCacheMaxSeconds)
        c.capExpiry(now: clock(), maxTTL: Timing().maxTTLSeconds)
        cache = c
    }

    /// Time on the service clock. Compare it with `expiresAt`.
    public var now: Date { clock() }

    public func fresh(_ key: String) -> Decision? { cache.fresh(key, now: clock()) }

    private func generation(_ key: String) -> Int { generation + (keyGeneration[key] ?? 0) }

    public func expiresAt(_ key: String) -> Date? { cache.expiresAt(key) }

    /// Cached decision, or a server check. `onPending` runs if the answer takes longer than
    /// `pending_ui_delay_ms`.
    public func decide(_ subject: Subject, onPending: (@MainActor () -> Void)? = nil) async -> Decision {
        let key = subject.key
        if let d = cache.fresh(key, now: clock()) { return d }
        var pendingTask: Task<Void, Never>?
        if let onPending {
            let delay = timing.pendingUIDelayMs
            pendingTask = Task { @MainActor in
                try? await Task.sleep(for: .milliseconds(Int(delay)))
                if !Task.isCancelled { onPending() }
            }
        }
        defer { pendingTask?.cancel() }
        let task: Task<Decision, Never>
        if let t = inflight[key] {
            task = t
        } else {
            task = Task { await self.fetch(subject) }
            inflight[key] = task
        }
        return await task.value
    }

    private func fetch(_ subject: Subject) async -> Decision {
        let key = subject.key
        defer { inflight[key] = nil }
        guard let api else { return fallback(key) }
        do {
            var attempt = 0
            while true {
                let gen = generation(key)
                let req = CheckRequest(subject: subject, sentAt: Date())
                let r = try await withTimeout(timing.checkTimeoutSeconds) { try await api.check(req, timeout: 60) }
                attempt += 1
                // The cache was cleared while the check ran: the answer may be from the old rules.
                if gen != generation(key), attempt < Self.maxRechecks { continue }
                let d = cache.store(r, forKey: key, now: clock(), maxTTL: timing.maxTTLSeconds)
                save()
                return d
            }
        } catch APIError.unpaired {
            onUnpaired?()
            return fallback(key)
        } catch {
            Log.info("check \(key) failed: \(error)")
            return fallback(key)
        }
    }

    private func fallback(_ key: String) -> Decision {
        let d = cache.fallback(
            key, now: clock(), staleMax: timing.staleCacheMaxSeconds, offlineDefault: offlineDefault)
        save()
        return d
    }

    public func markContinued(_ key: String) {
        cache.markContinued(key)
        save()
    }

    /// Returns the keys that were fresh.
    @discardableResult
    public func invalidate(keys: [String], all: Bool) -> [String] {
        if all {
            generation += 1
        } else {
            for k in keys { keyGeneration[k, default: 0] += 1 }
        }
        let dropped = all ? cache.invalidateAll(now: clock()) : cache.invalidate(keys, now: clock())
        save()
        return dropped
    }

    public func reset() {
        cache = DecisionCache()
        store?.delete()
    }

    private func save() { store?.save(cache) }
}
