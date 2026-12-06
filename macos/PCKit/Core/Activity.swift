import Foundation

/// One observation of the Mac state, taken about once per second.
public struct ActivitySample: Sendable, Equatable {
    public var screen: ScreenState
    /// Candidate subject: frontmost app, or the focused Chrome tab. Nil for exempt system UI or
    /// Chrome without a focused window or extension state.
    public var subject: Subject?
    public var secondsSinceInput: TimeInterval
    /// Web: the tab is audible or plays a video. App: it holds a `PreventUserIdleDisplaySleep` assertion.
    public var mediaPlaying: Bool

    public init(screen: ScreenState, subject: Subject?, secondsSinceInput: TimeInterval, mediaPlaying: Bool) {
        self.screen = screen
        self.subject = subject
        self.secondsSinceInput = secondsSinceInput
        self.mediaPlaying = mediaPlaying
    }
}

/// On-screen rules (device protocol > Usage).
public enum OnScreen {
    public struct Result: Sendable, Equatable {
        public var subject: Subject?
        public var idle: Bool
        /// End time for a segment that closes now: the last input time when idle.
        public var endAt: Date
    }

    public static func isIdle(secondsSinceInput: TimeInterval, mediaPlaying: Bool, idleSeconds: TimeInterval) -> Bool {
        secondsSinceInput >= idleSeconds && !mediaPlaying
    }

    public static func evaluate(_ s: ActivitySample, now: Date, idleSeconds: TimeInterval) -> Result {
        let idle = isIdle(
            secondsSinceInput: s.secondsSinceInput, mediaPlaying: s.mediaPlaying, idleSeconds: idleSeconds)
        guard s.screen == .active else { return Result(subject: nil, idle: idle, endAt: now) }
        if idle { return Result(subject: nil, idle: true, endAt: now - s.secondsSinceInput) }
        return Result(subject: s.subject, idle: false, endAt: now)
    }
}

/// Builds usage segments from on-screen subjects. Returns the segment versions to upload.
public struct SegmentBuilder: Sendable {
    public private(set) var current: UsageSegment?
    private var lastFlush: Date = .distantPast
    /// Last update where the open segment played media. Media keeps a segment on screen without input,
    /// so an idle end never goes back before it.
    private var lastMediaAt: Date?
    private let makeID: @Sendable () -> String

    public init(makeID: @escaping @Sendable () -> String = { UUID().uuidString.lowercased() }) {
        self.makeID = makeID
    }

    /// - Parameters:
    ///   - subject: on-screen subject, or nil.
    ///   - endAt: end time for a segment that closes because nothing is on screen (last input when idle).
    ///   - mediaPlaying: the on-screen subject plays media now.
    public mutating func update(subject: Subject?, now: Date, endAt: Date? = nil, mediaPlaying: Bool = false)
        -> [UsageSegment]
    {
        var out: [UsageSegment] = []
        if var open = current {
            if let subject, subject.key == open.subject.key, !Self.newWindow(subject, open.subject) {
                var next = subject
                // A missing title (no focused window for a moment) keeps the segment's document.
                if next.windowTitle == nil, let t = open.subject.fields["window_title"] {
                    next.fields["window_title"] = t
                }
                if next != open.subject {
                    open.subject = next
                    current = open
                }
                if mediaPlaying { lastMediaAt = now }
                return out
            }
            let end = subject == nil ? max(endAt ?? now, lastMediaAt ?? .distantPast) : now
            open.endedAt = max(open.startedAt, min(end, now))
            open.open = false
            out.append(open)
            current = nil
            lastMediaAt = nil
        }
        if let subject {
            let seg = UsageSegment(id: makeID(), subject: subject, startedAt: now, endedAt: now, open: true)
            current = seg
            lastFlush = now
            lastMediaAt = mediaPlaying ? now : nil
            out.append(seg)
        }
        return out
    }

    /// Another window or document of the same app: a new segment (device protocol > Usage).
    static func newWindow(_ s: Subject, _ open: Subject) -> Bool {
        guard s.kind == .app, let t = s.windowTitle, let o = open.windowTitle else { return false }
        return t != o
    }

    /// The open segment with a later `ended_at`, every `interval`.
    public mutating func flushIfDue(now: Date, interval: TimeInterval) -> UsageSegment? {
        guard var open = current, now.timeIntervalSince(lastFlush) >= interval else { return nil }
        open.endedAt = max(open.startedAt, now)
        current = open
        lastFlush = now
        return open
    }

    /// Closes the open segment (quit, sleep, unpair).
    public mutating func close(at: Date) -> UsageSegment? {
        update(subject: nil, now: at, endAt: at).first
    }
}

/// Usage segments with `background: true`: one open segment per subject key that plays media
/// and is not on screen. They can overlap the on-screen segment.
public struct BackgroundSegments: Sendable {
    public private(set) var open: [String: UsageSegment] = [:]
    private var lastFlush: Date = .distantPast
    private let makeID: @Sendable () -> String

    public init(makeID: @escaping @Sendable () -> String = { UUID().uuidString.lowercased() }) {
        self.makeID = makeID
    }

    /// Opens, closes and flushes segments for the subjects that play media now. Returns the versions to upload.
    public mutating func update(subjects: [Subject], now: Date, flushInterval: TimeInterval) -> [UsageSegment] {
        var out: [UsageSegment] = []
        let wanted = Dictionary(subjects.map { ($0.key, $0) }, uniquingKeysWith: { a, _ in a })
        for (key, var seg) in open where wanted[key] == nil {
            seg.endedAt = max(seg.startedAt, now)
            seg.open = false
            out.append(seg)
            open[key] = nil
        }
        let flush = now.timeIntervalSince(lastFlush) >= flushInterval
        if flush { lastFlush = now }
        for (key, subject) in wanted {
            if var seg = open[key] {
                seg.subject = subject
                if flush {
                    seg.endedAt = max(seg.startedAt, now)
                    out.append(seg)
                }
                open[key] = seg
            } else {
                let seg = UsageSegment(
                    id: makeID(), subject: subject, startedAt: now, endedAt: now, open: true, background: true)
                open[key] = seg
                out.append(seg)
            }
        }
        return out.sorted { $0.id < $1.id }
    }

    /// Closes all open segments (quit, sleep, unpair).
    public mutating func close(at: Date) -> [UsageSegment] {
        update(subjects: [], now: at, flushInterval: .infinity)
    }
}
