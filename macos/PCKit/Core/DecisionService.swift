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
    public var timing: Timing {
        didSet {
            if timing.maxTTLSeconds < oldValue.maxTTLSeconds {
                cache.capExpiry(now: clock(), maxTTL: timing.maxTTLSeconds)
            }
        }
    }
    public var unlock: UnlockState? {
        didSet {
            if oldValue != unlock { invalidate(keys: [], all: true) }
        }
    }
    public var offlineDefault: DecisionValue = .challenge
    public var api: (any DeviceAPI)?
    public var onUnpaired: (() -> Void)?

    private let store: JSONFileStore<DecisionCache>?
    private let clock: () -> Date
    private var inflight: [String: Task<Decision?, Never>] = [:]
    /// Bumped on invalidation. A check answer from an older generation is not stored.
    private var generation = 0
    private var keyGeneration: [String: Int] = [:]

    /// - Parameter clock: monotonic by default (`MonotonicClock`), so clock changes do not move expiry.
    public init(
        store: JSONFileStore<DecisionCache>?, timing: Timing = Timing(),
        clock: @escaping () -> Date = MonotonicClock.shared.now
    ) {
        self.store = store
        self.timing = timing
        self.clock = clock
        var c = store?.load() ?? DecisionCache()
        c.prune(now: clock(), staleMax: timing.staleCacheMaxSeconds)
        c.capExpiry(now: clock(), maxTTL: timing.maxTTLSeconds)
        cache = c
    }

    /// Time on the service clock. Compare it with `expiresAt`.
    public var now: Date { clock() }

    public func fresh(_ key: String) -> Decision? {
        if unlock?.isActive(now: clock()) == true {
            return Decision(subjectKey: key, value: .allow, source: "unlock")
        }
        return cache.fresh(key, now: clock())
    }

    private func generation(_ key: String) -> Int { generation + (keyGeneration[key] ?? 0) }

    /// The extension keeps the last restriction on the page during a recheck.
    public func coversPage(_ key: String) -> Bool {
        guard unlock?.isActive(now: now) != true, let entry = cache.entries[key] else { return false }
        return entry.decision.effective != .allow
    }

    public func expiresAt(_ key: String) -> Date? { cache.expiresAt(key) }

    /// Cached decision, or a server check. `onPending` runs if the answer takes longer than
    /// `pending_ui_delay_ms`.
    public func decide(_ subject: Subject, onPending: (@MainActor () -> Void)? = nil) async -> Decision {
        let key = subject.key
        if let d = fresh(key) { return d }
        var pendingTask: Task<Void, Never>?
        if let onPending {
            let delay = timing.pendingUIDelayMs
            pendingTask = Task { @MainActor in
                try? await Task.sleep(for: .milliseconds(Int(delay)))
                if !Task.isCancelled { onPending() }
            }
        }
        defer { pendingTask?.cancel() }
        while true {
            if let d = fresh(key) { return d }
            let gen = generation(key)
            let task = inflight[key] ?? Task { await self.fetch(subject, generation: gen) }
            inflight[key] = task
            let result = await task.value
            if generation(key) == gen, let result { return result }
        }
    }

    private func fetch(_ subject: Subject, generation gen: Int) async -> Decision? {
        let key = subject.key
        defer { if generation(key) == gen { inflight[key] = nil } }
        guard let api else { return fallback(key) }
        do {
            try Task.checkCancellation()
            let req = CheckRequest(subject: subject, sentAt: Date())
            let r = try await withTimeout(timing.checkTimeoutSeconds) { try await api.check(req, timeout: 60) }
            try Task.checkCancellation()
            let d = cache.store(r, forKey: key, now: clock(), maxTTL: timing.maxTTLSeconds)
            save()
            return d
        } catch {
            // The caller joins the new check after invalidation. Do not cache a fallback for the old check.
            if Task.isCancelled { return nil }
            if case APIError.unpaired = error {
                onUnpaired?()
            } else {
                Log.info("check \(key) failed: \(error)")
            }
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
        for key in all ? Array(inflight.keys) : keys { inflight.removeValue(forKey: key)?.cancel() }
        let dropped = all ? cache.invalidateAll(now: clock()) : cache.invalidate(keys, now: clock())
        save()
        return dropped
    }

    public func reset() {
        unlock = nil
        invalidate(keys: [], all: true)
        cache = DecisionCache()
        store?.delete()
    }

    private func save() { store?.save(cache) }
}
