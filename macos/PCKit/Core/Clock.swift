import Foundation

/// Wall time at process start plus monotonic time since then. Changes to the Mac clock do not
/// move it, so a kid cannot keep cached decisions alive by setting the clock back.
public final class MonotonicClock: Sendable {
    public static let shared = MonotonicClock()

    private let wallAtStart: Date
    private let monoAtStart: TimeInterval
    private let mono: @Sendable () -> TimeInterval

    public init(
        wall: @Sendable () -> Date = Date.init, mono: @escaping @Sendable () -> TimeInterval = MonotonicClock.uptime
    ) {
        self.mono = mono
        wallAtStart = wall()
        monoAtStart = mono()
    }

    public func now() -> Date { wallAtStart + (mono() - monoAtStart) }

    /// Seconds since boot, sleep included (Darwin `CLOCK_MONOTONIC`).
    @Sendable public static func uptime() -> TimeInterval {
        TimeInterval(clock_gettime_nsec_np(CLOCK_MONOTONIC)) / 1_000_000_000
    }
}

/// Stop reason from a notice that comes before the exit (power off, Sparkle update). The notice
/// counts only if the exit follows within `window` seconds: a cancelled logout must not make a
/// later quit or kill look like a shutdown.
public struct StopReasonHint: Sendable, Equatable {
    public static let window: TimeInterval = 60

    private var hint: StopReason?
    private var at: TimeInterval = 0

    public init() {}

    public mutating func note(_ reason: StopReason, at uptime: TimeInterval) {
        hint = reason
        at = uptime
    }

    /// The reason to send. `logout` and `shutdown` from the quit Apple event always win.
    public func resolve(_ requested: StopReason, at uptime: TimeInterval) -> StopReason {
        if requested == .logout || requested == .shutdown { return requested }
        guard let hint, uptime >= at, uptime - at <= Self.window else { return requested }
        return hint
    }
}

/// Runs `release` once: when the returned `done` runs, or after `timeout`, whichever comes first.
/// Holds system sleep until the `sleep` event is sent.
@MainActor
public func holdOnce(timeout: TimeInterval, release: @escaping @MainActor () -> Void) -> @MainActor () -> Void {
    var released = false
    let fire: @MainActor () -> Void = {
        guard !released else { return }
        released = true
        release()
    }
    Task { @MainActor in
        try? await Task.sleep(for: .seconds(timeout))
        fire()
    }
    return fire
}
