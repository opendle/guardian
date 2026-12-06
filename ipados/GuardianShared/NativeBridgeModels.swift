import Foundation
import PCKit

/// Inbound message from Safari `browser.runtime.sendNativeMessage`.
public enum NativeIncoming: Sendable, Equatable {
    public static let defaultPollTimeoutMs = 20_000
    public static let minPollTimeoutMs = 100
    public static let maxPollTimeoutMs = 30_000

    case poll(timeoutMs: Int)
    case ext(ExtInbound)

    public static func clampPollTimeout(_ ms: Int) -> Int {
        min(max(ms, minPollTimeoutMs), maxPollTimeoutMs)
    }

    public static func decode(_ data: Data) throws -> NativeIncoming {
        let value = try JSONCoding.decoder.decode(JSONValue.self, from: data)
        guard let type = value["type"]?.stringValue else { throw ExtDecodeError.noType }
        if type == "poll" {
            let raw = value["timeout_ms"]?.doubleValue.map(Int.init) ?? defaultPollTimeoutMs
            return .poll(timeoutMs: clampPollTimeout(raw))
        }
        return .ext(try ExtInbound.decode(data))
    }

    public static func decode(object: Any) throws -> NativeIncoming {
        guard JSONSerialization.isValidJSONObject(object) else { throw ExtDecodeError.noType }
        let data = try JSONSerialization.data(withJSONObject: object)
        return try decode(data)
    }
}

/// Reply envelope for Safari `browser.runtime.sendNativeMessage`.
/// Format: `{ "reply"?: <ExtOutbound>, "events": [<ExtOutbound>, ...] }`.
public struct NativeReply: Sendable, Equatable {
    public var reply: ExtOutbound?
    public var events: [ExtOutbound]

    public init(reply: ExtOutbound? = nil, events: [ExtOutbound] = []) {
        self.reply = reply
        self.events = events
    }

    public var json: JSONValue {
        var obj: [String: JSONValue] = ["events": .array(events.map(\.json))]
        if let reply { obj["reply"] = reply.json }
        return .object(obj)
    }

    public func encoded() -> Data {
        (try? JSONCoding.encoder.encode(json)) ?? Data(#"{"events":[]}"#.utf8)
    }

    public func dictionary() -> [String: Any] {
        (try? JSONSerialization.jsonObject(with: encoded())) as? [String: Any] ?? ["events": []]
    }
}
