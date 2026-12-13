import Foundation

// Device protocol v1 (docs/device-protocol.md). Field names follow the wire format.

public enum DecisionValue: String, Codable, Sendable {
    case allow, block, challenge
}

public struct NamedRef: Codable, Sendable, Hashable {
    public var id: String
    public var name: String
    public init(id: String, name: String) {
        self.id = id
        self.name = name
    }
}

// MARK: Pairing

public struct PairRequest: Codable, Sendable, Equatable {
    public var code: String
    public var platform: String
    public var osVersion: String
    public var clientVersion: String
    public var hardwareModel: String?

    enum CodingKeys: String, CodingKey {
        case code, platform
        case osVersion = "os_version"
        case clientVersion = "client_version"
        case hardwareModel = "hardware_model"
    }

    public init(
        code: String, platform: String = "macos", osVersion: String, clientVersion: String, hardwareModel: String?
    ) {
        self.code = code
        self.platform = platform
        self.osVersion = osVersion
        self.clientVersion = clientVersion
        self.hardwareModel = hardwareModel
    }
}

public struct PairResponse: Codable, Sendable, Equatable {
    public var deviceID: String
    public var deviceToken: String
    public var deviceName: String
    public var kid: NamedRef
    public var serverTime: Date

    enum CodingKeys: String, CodingKey {
        case deviceID = "device_id"
        case deviceToken = "device_token"
        case deviceName = "device_name"
        case kid
        case serverTime = "server_time"
    }
}

// MARK: Config

public struct Timing: Codable, Sendable, Equatable {
    public var heartbeatSeconds: Double = 60
    public var segmentFlushSeconds: Double = 15
    public var idleSeconds: Double = 120
    public var extensionMissingSeconds: Double = 20
    public var checkTimeoutSeconds: Double = 12
    public var pendingUIDelayMs: Double = 400
    public var maxTTLSeconds: Double = 3600
    public var staleCacheMaxSeconds: Double = 86400

    enum CodingKeys: String, CodingKey {
        case heartbeatSeconds = "heartbeat_seconds"
        case segmentFlushSeconds = "segment_flush_seconds"
        case idleSeconds = "idle_seconds"
        case extensionMissingSeconds = "extension_missing_seconds"
        case checkTimeoutSeconds = "check_timeout_seconds"
        case pendingUIDelayMs = "pending_ui_delay_ms"
        case maxTTLSeconds = "max_ttl_seconds"
        case staleCacheMaxSeconds = "stale_cache_max_seconds"
    }

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let d = Timing()
        func v(_ k: CodingKeys, _ def: Double) -> Double {
            ((try? c.decodeIfPresent(Double.self, forKey: k)) ?? nil) ?? def
        }
        heartbeatSeconds = v(.heartbeatSeconds, d.heartbeatSeconds)
        segmentFlushSeconds = v(.segmentFlushSeconds, d.segmentFlushSeconds)
        idleSeconds = v(.idleSeconds, d.idleSeconds)
        extensionMissingSeconds = v(.extensionMissingSeconds, d.extensionMissingSeconds)
        checkTimeoutSeconds = v(.checkTimeoutSeconds, d.checkTimeoutSeconds)
        pendingUIDelayMs = v(.pendingUIDelayMs, d.pendingUIDelayMs)
        maxTTLSeconds = v(.maxTTLSeconds, d.maxTTLSeconds)
        staleCacheMaxSeconds = v(.staleCacheMaxSeconds, d.staleCacheMaxSeconds)
    }
}

/// A terminal command to look for (device protocol > Terminal commands).
public struct WatchedProcess: Codable, Sendable, Equatable, Hashable {
    public var name: String
    public var label: String

    public init(name: String, label: String) {
        self.name = name
        self.label = label
    }
}

public struct DeviceConfig: Codable, Sendable, Equatable {
    public var unlockedUntil: Date?
    // Older servers omit this key. An explicit null ends an active unlock.
    public private(set) var hasUnlockStatus = true
    public var configVersion: Int
    public var device: NamedRef
    public var kid: NamedRef
    public var timing: Timing
    public var offlineDefaultAction: DecisionValue
    public var processes: [WatchedProcess]

    enum CodingKeys: String, CodingKey {
        case configVersion = "config_version"
        case unlockedUntil = "unlocked_until"
        case device, kid, timing
        case offlineDefaultAction = "offline_default_action"
        case processes
    }

    public init(
        configVersion: Int, device: NamedRef, kid: NamedRef, timing: Timing, offlineDefaultAction: DecisionValue,
        processes: [WatchedProcess] = [], unlockedUntil: Date? = nil
    ) {
        self.unlockedUntil = unlockedUntil
        self.configVersion = configVersion
        self.device = device
        self.kid = kid
        self.timing = timing
        self.offlineDefaultAction = offlineDefaultAction
        self.processes = processes
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        configVersion = try c.decode(Int.self, forKey: .configVersion)
        hasUnlockStatus = c.contains(.unlockedUntil)
        unlockedUntil = try c.decodeIfPresent(Date.self, forKey: .unlockedUntil)
        device = try c.decode(NamedRef.self, forKey: .device)
        kid = try c.decode(NamedRef.self, forKey: .kid)
        timing = try c.decode(Timing.self, forKey: .timing)
        offlineDefaultAction = try c.decode(DecisionValue.self, forKey: .offlineDefaultAction)
        // Older servers and saved configs have no `processes`.
        processes = (try? c.decodeIfPresent([WatchedProcess].self, forKey: .processes)) ?? []
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(configVersion, forKey: .configVersion)
        if hasUnlockStatus { try c.encode(unlockedUntil, forKey: .unlockedUntil) }
        try c.encode(device, forKey: .device)
        try c.encode(kid, forKey: .kid)
        try c.encode(timing, forKey: .timing)
        try c.encode(offlineDefaultAction, forKey: .offlineDefaultAction)
        try c.encode(processes, forKey: .processes)
    }

    public func updatedUnlock(_ current: UnlockState?, now: Date) -> UnlockState? {
        guard hasUnlockStatus else { return current }
        guard let unlockedUntil, unlockedUntil > now else { return nil }
        if let current, current.until == unlockedUntil, current.isActive(now: now) { return current }
        return UnlockState(startedAt: now, until: unlockedUntil)
    }
}

// MARK: Check

public struct CheckRequest: Codable, Sendable, Equatable {
    public var subject: Subject
    public var sentAt: Date
    enum CodingKeys: String, CodingKey {
        case subject
        case sentAt = "sent_at"
    }
    public init(subject: Subject, sentAt: Date) {
        self.subject = subject
        self.sentAt = sentAt
    }
}

public struct CheckResponse: Codable, Sendable, Equatable {
    public var checkID: String
    public var subjectKey: String
    public var decision: DecisionValue
    public var source: String
    public var reason: String?
    public var ttlSeconds: Double
    public var llmPending: Bool
    public var requestID: String?
    public var requestExpiresAt: Date?

    enum CodingKeys: String, CodingKey {
        case checkID = "check_id"
        case subjectKey = "subject_key"
        case decision, source, reason
        case ttlSeconds = "ttl_seconds"
        case llmPending = "llm_pending"
        case requestID = "request_id"
        case requestExpiresAt = "request_expires_at"
    }

    public init(
        checkID: String, subjectKey: String, decision: DecisionValue, source: String, reason: String?,
        ttlSeconds: Double, llmPending: Bool, requestID: String? = nil, requestExpiresAt: Date? = nil
    ) {
        self.checkID = checkID
        self.subjectKey = subjectKey
        self.decision = decision
        self.source = source
        self.reason = reason
        self.ttlSeconds = ttlSeconds
        self.llmPending = llmPending
        self.requestID = requestID
        self.requestExpiresAt = requestExpiresAt
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        checkID = try c.decode(String.self, forKey: .checkID)
        subjectKey = try c.decode(String.self, forKey: .subjectKey)
        decision = try c.decode(DecisionValue.self, forKey: .decision)
        source = try c.decodeIfPresent(String.self, forKey: .source) ?? "rule"
        reason = try c.decodeIfPresent(String.self, forKey: .reason)
        ttlSeconds = try c.decode(Double.self, forKey: .ttlSeconds)
        llmPending = try c.decodeIfPresent(Bool.self, forKey: .llmPending) ?? false
        requestID = try c.decodeIfPresent(String.self, forKey: .requestID)
        requestExpiresAt = try c.decodeIfPresent(Date.self, forKey: .requestExpiresAt)
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(checkID, forKey: .checkID)
        try c.encode(subjectKey, forKey: .subjectKey)
        try c.encode(decision, forKey: .decision)
        try c.encode(source, forKey: .source)
        try c.encode(reason, forKey: .reason)
        try c.encode(Int(ttlSeconds), forKey: .ttlSeconds)
        try c.encode(llmPending, forKey: .llmPending)
        if let requestID { try c.encode(requestID, forKey: .requestID) }
        if let requestExpiresAt { try c.encode(requestExpiresAt, forKey: .requestExpiresAt) }
    }
}

// MARK: Usage

public struct UsageSegment: Codable, Sendable, Equatable {
    public var id: String
    public var subject: Subject
    public var startedAt: Date
    public var endedAt: Date
    public var open: Bool
    /// Media plays in a subject that is not on screen. Sent only when true.
    public var background: Bool

    enum CodingKeys: String, CodingKey {
        case id, subject
        case startedAt = "started_at"
        case endedAt = "ended_at"
        case open, background
    }

    public init(id: String, subject: Subject, startedAt: Date, endedAt: Date, open: Bool, background: Bool = false) {
        self.id = id
        self.subject = subject
        self.startedAt = startedAt
        self.endedAt = endedAt
        self.open = open
        self.background = background
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        subject = try c.decode(Subject.self, forKey: .subject)
        startedAt = try c.decode(Date.self, forKey: .startedAt)
        endedAt = try c.decode(Date.self, forKey: .endedAt)
        open = try c.decode(Bool.self, forKey: .open)
        background = try c.decodeIfPresent(Bool.self, forKey: .background) ?? false
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id)
        try c.encode(subject, forKey: .subject)
        try c.encode(startedAt, forKey: .startedAt)
        try c.encode(endedAt, forKey: .endedAt)
        try c.encode(open, forKey: .open)
        if background { try c.encode(true, forKey: .background) }
    }
}

public struct UsageRequest: Codable, Sendable, Equatable {
    public var sentAt: Date
    public var segments: [UsageSegment]
    enum CodingKeys: String, CodingKey {
        case sentAt = "sent_at"
        case segments
    }
    public init(sentAt: Date, segments: [UsageSegment]) {
        self.sentAt = sentAt
        self.segments = segments
    }
}

public struct AcceptedResponse: Codable, Sendable, Equatable {
    public var accepted: Int
}

// MARK: Challenge response

public enum ChallengeChoice: String, Codable, Sendable {
    case `continue`
    case goBack = "go_back"
}

public struct ChallengeResponseRequest: Codable, Sendable, Equatable {
    public var id: String
    public var checkID: String?
    public var subject: Subject
    public var choice: ChallengeChoice
    public var at: Date
    public var sentAt: Date

    enum CodingKeys: String, CodingKey {
        case id
        case checkID = "check_id"
        case subject, choice, at
        case sentAt = "sent_at"
    }

    public init(id: String, checkID: String?, subject: Subject, choice: ChallengeChoice, at: Date, sentAt: Date) {
        self.id = id
        self.checkID = checkID
        self.subject = subject
        self.choice = choice
        self.at = at
        self.sentAt = sentAt
    }
}

// MARK: Access requests

public struct AccessRequestCreate: Codable, Sendable, Equatable {
    public var id: String
    public var checkID: String?
    public var subject: Subject
    public var message: String?

    enum CodingKeys: String, CodingKey {
        case id
        case checkID = "check_id"
        case subject, message
    }

    public init(id: String, checkID: String?, subject: Subject, message: String?) {
        self.id = id
        self.checkID = checkID
        self.subject = subject
        self.message = message
    }
}

public enum AccessRequestState: String, Codable, Sendable {
    case pending, approved, denied, expired
}

public struct GrantScope: Codable, Sendable, Equatable {
    public var kind: String
    public var value: String
    public var label: String
}

public struct Grant: Codable, Sendable, Equatable {
    public var endsAt: Date
    public var scope: GrantScope
    enum CodingKeys: String, CodingKey {
        case endsAt = "ends_at"
        case scope
    }
}

public struct AccessRequestCreated: Codable, Sendable, Equatable {
    public var requestID: String
    public var status: AccessRequestState
    public var expiresAt: Date

    enum CodingKeys: String, CodingKey {
        case requestID = "request_id"
        case status
        case expiresAt = "expires_at"
    }

    public init(requestID: String, status: AccessRequestState, expiresAt: Date) {
        self.requestID = requestID
        self.status = status
        self.expiresAt = expiresAt
    }
}

public struct AccessRequestStatus: Codable, Sendable, Equatable {
    public var requestID: String
    public var status: AccessRequestState
    public var grant: Grant?

    enum CodingKeys: String, CodingKey {
        case requestID = "request_id"
        case status, grant
    }

    public init(requestID: String, status: AccessRequestState, grant: Grant?) {
        self.requestID = requestID
        self.status = status
        self.grant = grant
    }
}

// MARK: Heartbeat

public enum ScreenState: String, Codable, Sendable {
    case active, locked, asleep
}

public enum ExtensionStatus: String, Codable, Sendable {
    case ok, missing, unknown
}

public struct UnlockRequest: Codable, Sendable, Equatable {
    public var code: String
    public var sentAt: Date

    enum CodingKeys: String, CodingKey {
        case code
        case sentAt = "sent_at"
    }

    public init(code: String, sentAt: Date) {
        self.code = code
        self.sentAt = sentAt
    }
}

public struct UnlockResponse: Codable, Sendable, Equatable {
    public var until: Date
    public var minutes: Int

    public init(until: Date, minutes: Int) {
        self.until = until
        self.minutes = minutes
    }
}

public struct HeartbeatRequest: Codable, Sendable, Equatable {
    public struct ExtensionInfo: Codable, Sendable, Equatable {
        public var status: ExtensionStatus
        public var version: String?
        public var instances: Int
        public init(status: ExtensionStatus, version: String?, instances: Int) {
            self.status = status
            self.version = version
            self.instances = instances
        }
    }

    public struct State: Codable, Sendable, Equatable {
        public var screen: ScreenState
        public var idle: Bool
        public var subjectKey: String?
        public var `extension`: ExtensionInfo
        public var queueLength: Int

        enum CodingKeys: String, CodingKey {
            case screen, idle
            case subjectKey = "subject_key"
            case `extension`
            case queueLength = "queue_length"
        }

        public init(screen: ScreenState, idle: Bool, subjectKey: String?, extension: ExtensionInfo, queueLength: Int) {
            self.screen = screen
            self.idle = idle
            self.subjectKey = subjectKey
            self.extension = `extension`
            self.queueLength = queueLength
        }
    }

    public var sentAt: Date
    public var sessionID: String
    public var state: State

    enum CodingKeys: String, CodingKey {
        case sentAt = "sent_at"
        case sessionID = "session_id"
        case state
    }

    public init(sentAt: Date, sessionID: String, state: State) {
        self.sentAt = sentAt
        self.sessionID = sessionID
        self.state = state
    }
}

public struct HeartbeatResponse: Codable, Sendable, Equatable {
    public var serverTime: Date
    public var configVersion: Int
    enum CodingKeys: String, CodingKey {
        case serverTime = "server_time"
        case configVersion = "config_version"
    }
}

// MARK: Events

public struct DeviceEvent: Codable, Sendable, Equatable {
    public enum Kind: String, Codable, Sendable {
        case started, stopping, sleep, wake, unpair, relocked
        case extensionMissing = "extension_missing"
        case extensionOK = "extension_ok"
    }

    public var id: String
    public var type: Kind
    public var at: Date
    public var sessionID: String
    public var data: JSONValue

    enum CodingKeys: String, CodingKey {
        case id, type, at
        case sessionID = "session_id"
        case data
    }

    public init(
        id: String = UUID().uuidString.lowercased(), type: Kind, at: Date, sessionID: String, data: JSONValue = [:]
    ) {
        self.id = id
        self.type = type
        self.at = at
        self.sessionID = sessionID
        self.data = data
    }
}

public enum StopReason: String, Codable, Sendable {
    case quit, signal, logout, shutdown, update
}

public struct StartedData: Codable, Sendable, Equatable {
    public struct PreviousRun: Codable, Sendable, Equatable {
        public var sessionID: String?
        public var lastAliveAt: Date?
        public var cleanExit: Bool
        enum CodingKeys: String, CodingKey {
            case sessionID = "session_id"
            case lastAliveAt = "last_alive_at"
            case cleanExit = "clean_exit"
        }
        public init(sessionID: String?, lastAliveAt: Date?, cleanExit: Bool) {
            self.sessionID = sessionID
            self.lastAliveAt = lastAliveAt
            self.cleanExit = cleanExit
        }
    }

    public var clientVersion: String
    public var osVersion: String
    public var bootTime: Date
    public var previousRun: PreviousRun

    enum CodingKeys: String, CodingKey {
        case clientVersion = "client_version"
        case osVersion = "os_version"
        case bootTime = "boot_time"
        case previousRun = "previous_run"
    }

    public init(clientVersion: String, osVersion: String, bootTime: Date, previousRun: PreviousRun) {
        self.clientVersion = clientVersion
        self.osVersion = osVersion
        self.bootTime = bootTime
        self.previousRun = previousRun
    }
}

public struct EventsRequest: Codable, Sendable, Equatable {
    public var sentAt: Date
    public var events: [DeviceEvent]
    enum CodingKeys: String, CodingKey {
        case sentAt = "sent_at"
        case events
    }
    public init(sentAt: Date, events: [DeviceEvent]) {
        self.sentAt = sentAt
        self.events = events
    }
}

// MARK: Messages

public struct KidMessage: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var senderName: String
    public var body: String
    public var createdAt: Date
    public var expiresAt: Date

    enum CodingKeys: String, CodingKey {
        case id = "message_id"
        case senderName = "sender_name"
        case body
        case createdAt = "created_at"
        case expiresAt = "expires_at"
    }

    public init(id: String, senderName: String, body: String, createdAt: Date, expiresAt: Date) {
        self.id = id
        self.senderName = senderName
        self.body = body
        self.createdAt = createdAt
        self.expiresAt = expiresAt
    }
}

public enum MessageRespondAction: String, Codable, Sendable {
    case ack, reply
}

public struct MessageRespondRequest: Codable, Sendable, Equatable {
    public var action: MessageRespondAction
    public var body: String?

    public init(action: MessageRespondAction, body: String? = nil) {
        self.action = action
        self.body = body
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(action, forKey: .action)
        if let body { try c.encode(body, forKey: .body) }
    }
}

public enum MessageRespondStatus: String, Codable, Sendable {
    case acknowledged, replied
}

public struct MessageRespondResponse: Codable, Sendable, Equatable {
    public var messageID: String
    public var status: MessageRespondStatus

    enum CodingKeys: String, CodingKey {
        case messageID = "message_id"
        case status
    }

    public init(messageID: String, status: MessageRespondStatus) {
        self.messageID = messageID
        self.status = status
    }
}

// MARK: Errors

public struct ErrorBody: Codable, Sendable, Equatable {
    public struct Detail: Codable, Sendable, Equatable {
        public var code: String
        public var message: String
    }
    public var error: Detail
}

// MARK: Stream

public enum StreamEvent: Sendable, Equatable {
    case hello(configVersion: Int, serverTime: Date?)
    case invalidateCache(keys: [String], all: Bool)
    case configChanged(configVersion: Int)
    case requestResolved(AccessRequestStatus)
    case message(KidMessage)
    case messageDismissed(messageID: String)
    case unpaired
    case unknown(String)

    public init(event: String, data: Data) throws {
        let d = JSONCoding.decoder
        let v = (try? d.decode(JSONValue.self, from: data)) ?? [:]
        switch event {
        case "hello":
            self = .hello(
                configVersion: Int(v["config_version"]?.doubleValue ?? 0),
                serverTime: v["server_time"]?.stringValue.flatMap(ProtocolDate.parse))
        case "invalidate_cache":
            let keys = (v["keys"].flatMap { (try? $0.decode([String].self)) }) ?? []
            self = .invalidateCache(keys: keys, all: v["all"]?.boolValue ?? false)
        case "config_changed":
            self = .configChanged(configVersion: Int(v["config_version"]?.doubleValue ?? 0))
        case "request_resolved":
            self = .requestResolved(try d.decode(AccessRequestStatus.self, from: data))
        case "message":
            self = .message(try d.decode(KidMessage.self, from: data))
        case "message_dismissed":
            self = .messageDismissed(messageID: v["message_id"]?.stringValue ?? "")
        case "unpaired":
            self = .unpaired
        default:
            self = .unknown(event)
        }
    }
}
