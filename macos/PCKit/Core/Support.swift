import Foundation
import os

public enum Log {
    static let logger = Logger(subsystem: "io.github.tubededentifrice.ParentalControl", category: "app")

    public static func info(_ message: String) {
        logger.info("\(message, privacy: .public)")
        echo(message)
    }

    public static func error(_ message: String) {
        logger.error("\(message, privacy: .public)")
        echo("error: " + message)
    }

    /// Debug builds also write to stderr (visible with `make dev`).
    private static func echo(_ message: String) {
        #if DEBUG
            FileHandle.standardError.write(Data("[pc] \(message)\n".utf8))
        #endif
    }
}

/// Retry delays: `steps` then the last value.
public struct Backoff: Sendable, Equatable {
    public let steps: [TimeInterval]
    public private(set) var attempt = 0

    public init(steps: [TimeInterval]) { self.steps = steps }

    /// Device protocol errors: 1 s, 2 s, 4 s … max 60 s.
    public static var requests: Backoff { Backoff(steps: [1, 2, 4, 8, 16, 32, 60]) }
    /// Stream reconnect: 1 s, 2 s, 5 s, 10 s, 30 s max.
    public static var stream: Backoff { Backoff(steps: [1, 2, 5, 10, 30]) }

    public mutating func next() -> TimeInterval {
        defer { attempt += 1 }
        return steps[min(attempt, steps.count - 1)]
    }

    public mutating func reset() { attempt = 0 }
}

/// Server-sent events parser. Feed bytes; get complete events.
public struct SSEParser: Sendable {
    public struct Event: Sendable, Equatable {
        public var event: String
        public var data: String
    }

    private var line: [UInt8] = []
    private var eventName = ""
    private var dataLines: [String] = []
    private var lastWasCR = false

    public init() {}

    public mutating func feed(_ bytes: some Sequence<UInt8>) -> [Event] {
        var out: [Event] = []
        for b in bytes {
            if b == 0x0A, lastWasCR {
                lastWasCR = false
                continue
            }
            lastWasCR = b == 0x0D
            if b == 0x0A || b == 0x0D {
                if let e = endLine() { out.append(e) }
            } else {
                line.append(b)
            }
        }
        return out
    }

    private mutating func endLine() -> Event? {
        let text = String(decoding: line, as: UTF8.self)
        line.removeAll(keepingCapacity: true)
        if text.isEmpty {
            defer {
                eventName = ""
                dataLines = []
            }
            guard !dataLines.isEmpty || !eventName.isEmpty else { return nil }
            return Event(event: eventName.isEmpty ? "message" : eventName, data: dataLines.joined(separator: "\n"))
        }
        if text.hasPrefix(":") { return nil }
        let (field, value): (Substring, Substring)
        if let i = text.firstIndex(of: ":") {
            field = text[..<i]
            var v = text[text.index(after: i)...]
            if v.hasPrefix(" ") { v = v.dropFirst() }
            value = v
        } else {
            field = Substring(text)
            value = ""
        }
        switch field {
        case "event": eventName = String(value)
        case "data": dataLines.append(String(value))
        default: break
        }
        return nil
    }
}

extension String {
    /// Pairing code input: case-insensitive, ignores `-` and spaces.
    public static func normalizedPairingCode(_ raw: String) -> String {
        raw.uppercased().filter { !$0.isWhitespace && $0 != "-" }
    }

    /// `XXXX-XXXX` for display.
    public static func displayPairingCode(_ raw: String) -> String {
        let n = String(normalizedPairingCode(raw).prefix(8))
        return n.count > 4 ? "\(n.prefix(4))-\(n.dropFirst(4))" : n
    }
}

/// Normalizes the server URL the parent types: adds https, removes the trailing slash.
public func normalizedServerURL(_ raw: String) -> URL? {
    var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !s.isEmpty else { return nil }
    if !s.contains("://") { s = "https://" + s }
    while s.hasSuffix("/") { s.removeLast() }
    guard let u = URL(string: s), let scheme = u.scheme, ["http", "https"].contains(scheme), u.host != nil else {
        return nil
    }
    return u
}
