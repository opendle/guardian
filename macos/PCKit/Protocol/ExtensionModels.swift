import CryptoKit
import Foundation

// Extension protocol v1 (docs/extension-protocol.md).

public enum ExtensionProtocol {
    public static let version = 1
    /// Unpacked install (ID from the manifest `key`).
    public static let extensionID = "bmelmhjknkcpdfhhpjhdmdpbjmjogcag"
    /// Chrome Web Store item, installed by the Chrome profile policy or directly from the store.
    public static let storeExtensionID = "pdpmlknfdjomcnfcjofgmcblfipjiado"
    public static let storeURL = URL(
        string: "https://chromewebstore.google.com/detail/guardian/\(storeExtensionID)")!
    public static let origin = "chrome-extension://\(extensionID)"
    public static let origins = [storeExtensionID, extensionID].map { "chrome-extension://\($0)" }
    public static let closeBadToken: UInt16 = 4401
    /// The store extension (installed by policy) has no `config.json`, so it has no token. It sends "".
    /// Prod builds accept only the fixed extension origin, so the origin check stays.
    public static let policyToken = ""
}

public struct ExtTab: Codable, Sendable, Equatable {
    public var tabID: Int
    public var windowID: Int?
    public var subject: Subject
    public var mediaPlaying: Bool

    enum CodingKeys: String, CodingKey {
        case tabID = "tab_id"
        case windowID = "window_id"
        case subject
        case mediaPlaying = "media_playing"
    }

    public init(tabID: Int, windowID: Int?, subject: Subject, mediaPlaying: Bool) {
        self.tabID = tabID
        self.windowID = windowID
        self.subject = subject
        self.mediaPlaying = mediaPlaying
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        tabID = try c.decode(Int.self, forKey: .tabID)
        windowID = try c.decodeIfPresent(Int.self, forKey: .windowID)
        subject = try c.decode(Subject.self, forKey: .subject)
        mediaPlaying = try c.decodeIfPresent(Bool.self, forKey: .mediaPlaying) ?? false
    }
}

/// Messages from the extension.
public enum ExtInbound: Sendable, Equatable {
    case hello(
        id: String, token: String, protocolVersion: Int, extensionVersion: String, instanceID: String,
        chromeVersion: String?)
    case heartbeat(windowFocused: Bool)
    /// `mediaTabs`: other tabs that play media (`media_tabs`).
    case state(windowFocused: Bool, tab: ExtTab?, mediaTabs: [ExtTab] = [])
    case check(id: String, tabID: Int, subject: Subject)
    case challengeResponse(id: String, tabID: Int, checkID: String?, subject: Subject, choice: ChallengeChoice)
    /// `requestID`: stable over retries; nil from old extensions.
    case accessRequest(
        id: String, tabID: Int, requestID: String? = nil, checkID: String?, subject: Subject, message: String?)
    case unknown(type: String, id: String?)

    public static func decode(_ data: Data) throws -> ExtInbound {
        let v = try JSONCoding.decoder.decode(JSONValue.self, from: data)
        guard let type = v["type"]?.stringValue else { throw ExtDecodeError.noType }
        func str(_ k: String) throws -> String {
            guard let s = v[k]?.stringValue else { throw ExtDecodeError.missing(k) }
            return s
        }
        func int(_ k: String) throws -> Int {
            guard let n = v[k]?.doubleValue else { throw ExtDecodeError.missing(k) }
            return Int(n)
        }
        func subject() throws -> Subject {
            guard let s = v["subject"] else { throw ExtDecodeError.missing("subject") }
            return try s.decode(Subject.self)
        }
        switch type {
        case "hello":
            return .hello(
                id: try str("id"), token: try str("token"), protocolVersion: Int(v["protocol"]?.doubleValue ?? 1),
                extensionVersion: try str("extension_version"), instanceID: try str("instance_id"),
                chromeVersion: v["chrome_version"]?.stringValue)
        case "heartbeat":
            return .heartbeat(windowFocused: v["window_focused"]?.boolValue ?? false)
        case "state":
            let tab: ExtTab? = (v["tab"] == nil || v["tab"] == .null) ? nil : try v["tab"]!.decode(ExtTab.self)
            let media: [ExtTab] =
                try v["media_tabs"]?.arrayValue?.map {
                    var t = try $0.decode(ExtTab.self)
                    t.mediaPlaying = true
                    return t
                } ?? []
            return .state(windowFocused: v["window_focused"]?.boolValue ?? false, tab: tab, mediaTabs: media)
        case "check":
            return .check(id: try str("id"), tabID: try int("tab_id"), subject: try subject())
        case "challenge_response":
            guard let choice = ChallengeChoice(rawValue: try str("choice")) else {
                throw ExtDecodeError.missing("choice")
            }
            return .challengeResponse(
                id: try str("id"), tabID: try int("tab_id"), checkID: v["check_id"]?.stringValue,
                subject: try subject(),
                choice: choice)
        case "access_request":
            return .accessRequest(
                id: try str("id"), tabID: try int("tab_id"), requestID: v["request_id"]?.stringValue,
                checkID: v["check_id"]?.stringValue,
                subject: try subject(),
                message: v["message"]?.stringValue)
        default:
            return .unknown(type: type, id: v["id"]?.stringValue)
        }
    }
}

public enum ExtDecodeError: Error, Equatable {
    case noType
    case missing(String)
}

/// Decision values sent to the extension (`pending` added to the device decisions).
public enum ExtDecision: String, Codable, Sendable {
    case allow, block, challenge, pending
}

/// Messages to the extension.
public enum ExtOutbound: Sendable, Equatable {
    case helloAck(replyTo: String, appVersion: String, extensionVersion: String, paired: Bool, pendingUIDelayMs: Int)
    case decision(
        replyTo: String?, tabID: Int, subjectKey: String, decision: ExtDecision, reason: String?, source: String?,
        checkID: String?, requestID: String? = nil, requestExpiresAt: Date? = nil)
    case ack(replyTo: String)
    case accessRequestAck(replyTo: String, requestID: String, status: AccessRequestState, expiresAt: Date)
    case requestResolved(AccessRequestStatus)
    case recheck(subjectKeys: [String]?, all: Bool)
    case reload(extensionVersion: String)
    case error(replyTo: String?, code: String, message: String)

    public var json: JSONValue {
        var o: [String: JSONValue]
        switch self {
        case .helloAck(let r, let app, let ext, let paired, let delay):
            o = [
                "type": "hello_ack", "reply_to": .string(r), "app_version": .string(app),
                "extension_version": .string(ext), "paired": .bool(paired),
                "timing": ["pending_ui_delay_ms": .number(Double(delay))],
            ]
        case .decision(let r, let tab, let key, let d, let reason, let source, let checkID, let reqID, let reqExp):
            o = [
                "type": "decision", "tab_id": .number(Double(tab)), "subject_key": .string(key),
                "decision": .string(d.rawValue),
            ]
            if let r { o["reply_to"] = .string(r) }
            if let reason { o["reason"] = .string(reason) }
            if let source { o["source"] = .string(source) }
            if let checkID { o["check_id"] = .string(checkID) }
            if let reqID { o["request_id"] = .string(reqID) }
            if let reqExp { o["request_expires_at"] = .string(ProtocolDate.string(reqExp)) }
        case .ack(let r):
            o = ["type": "ack", "reply_to": .string(r)]
        case .accessRequestAck(let r, let id, let status, let expires):
            o = [
                "type": "access_request_ack", "reply_to": .string(r), "request_id": .string(id),
                "status": .string(status.rawValue), "expires_at": .string(ProtocolDate.string(expires)),
            ]
        case .requestResolved(let s):
            o = (try? JSONValue(encoding: s))?.objectValue ?? [:]
            o["type"] = "request_resolved"
        case .recheck(let keys, let all):
            o = ["type": "recheck"]
            if let keys { o["subject_keys"] = .array(keys.map { .string($0) }) }
            if all { o["all"] = true }
        case .reload(let v):
            o = ["type": "reload", "extension_version": .string(v)]
        case .error(let r, let code, let message):
            o = ["type": "error", "code": .string(code), "message": .string(message)]
            if let r { o["reply_to"] = .string(r) }
        }
        return .object(o)
    }

    public func encoded() -> Data {
        (try? JSONCoding.encoder.encode(json)) ?? Data()
    }
}

public enum ExtensionID {
    /// Chrome extension ID from the manifest `key`: SHA-256 of the DER public key, first 16 bytes, nibbles as a–p.
    public static func fromManifestKey(_ base64: String) -> String? {
        guard let der = Data(base64Encoded: base64) else { return nil }
        let digest = SHA256.hash(data: der)
        return String(digest.prefix(16).flatMap { [$0 >> 4, $0 & 0x0F] }.map { Character(UnicodeScalar(97 + $0)) })
    }
}
