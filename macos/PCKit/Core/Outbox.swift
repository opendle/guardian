import Foundation

/// Offline queue for events and usage segments. Upserts by ID, sends oldest first.
public struct Outbox: Codable, Sendable, Equatable {
    public struct Item<T: Codable & Sendable & Equatable>: Codable, Sendable, Equatable {
        public var value: T
        /// Bumped on each upsert, so a send that raced with an update does not remove the newer version.
        public var rev: Int
    }

    public static let maxAge: TimeInterval = 7 * 86400
    public static let batchSize = 500

    public private(set) var events: [String: Item<DeviceEvent>] = [:]
    public private(set) var segments: [String: Item<UsageSegment>] = [:]

    public init() {}

    public var count: Int { events.count + segments.count }

    public mutating func add(_ e: DeviceEvent) {
        events[e.id] = Item(value: e, rev: (events[e.id]?.rev ?? 0) + 1)
    }

    public mutating func add(_ s: UsageSegment) {
        segments[s.id] = Item(value: s, rev: (segments[s.id]?.rev ?? 0) + 1)
    }

    public func eventBatch(limit: Int = batchSize) -> [Item<DeviceEvent>] {
        Array(events.values.sorted { ($0.value.at, $0.value.id) < ($1.value.at, $1.value.id) }.prefix(limit))
    }

    public func segmentBatch(limit: Int = batchSize) -> [Item<UsageSegment>] {
        Array(
            segments.values.sorted { ($0.value.startedAt, $0.value.id) < ($1.value.startedAt, $1.value.id) }
                .prefix(limit))
    }

    public mutating func sent(events sent: [Item<DeviceEvent>]) {
        for i in sent where events[i.value.id]?.rev == i.rev { events[i.value.id] = nil }
    }

    public mutating func sent(segments sent: [Item<UsageSegment>]) {
        for i in sent where segments[i.value.id]?.rev == i.rev { segments[i.value.id] = nil }
    }

    public mutating func prune(now: Date) {
        events = events.filter { now.timeIntervalSince($0.value.value.at) < Self.maxAge }
        segments = segments.filter {
            let s = $0.value.value
            guard now.timeIntervalSince(s.endedAt) < Self.maxAge else { return false }
            return Self.isValidSubject(s.subject)
        }
    }

    private static func isValidSubject(_ subject: Subject) -> Bool {
        switch subject.kind {
        case .web: !(subject.url ?? "").isEmpty
        case .app: !(subject.bundleID ?? "").isEmpty
        }
    }

    /// Segments left open by a previous run (crash, kill) end at their last flush.
    public mutating func closeOrphanSegments() {
        for (id, item) in segments where item.value.open {
            var s = item.value
            s.open = false
            segments[id] = Item(value: s, rev: item.rev + 1)
        }
    }

    public mutating func removeAll() {
        events = [:]
        segments = [:]
    }
}

/// Small JSON file persistence with atomic writes.
public struct JSONFileStore<T: Codable>: Sendable {
    public let url: URL

    public init(url: URL) { self.url = url }

    public func load() -> T? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONCoding.decoder.decode(T.self, from: data)
    }

    public func save(_ value: T) {
        do {
            try FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try JSONCoding.encoder.encode(value).write(to: url, options: .atomic)
        } catch {
            Log.error("save \(url.lastPathComponent): \(error)")
        }
    }

    public func delete() { try? FileManager.default.removeItem(at: url) }
}
