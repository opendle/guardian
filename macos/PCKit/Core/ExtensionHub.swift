import Foundation

@MainActor
public protocol ExtensionHubDelegate: AnyObject {
    var hubPaired: Bool { get }
    /// Nil when the app is not paired.
    func hubCheck(_ subject: Subject, onPending: @escaping @MainActor () -> Void) async -> Decision?
    func hubChallengeResponse(subject: Subject, checkID: String?, choice: ChallengeChoice)
    func hubAccessRequest(id: String, subject: Subject, checkID: String?, message: String?) async throws
        -> AccessRequestCreated
    func hubStateChanged()
}

/// Extension protocol logic over `ExtensionServer` connections: hello and token, instances,
/// focused tab, request routing.
@MainActor
public final class ExtensionHub {
    public struct Instance: Sendable, Equatable {
        public var connection: UUID
        public var instanceID: String
        public var version: String
        public var chromeVersion: String?
        public var windowFocused = false
        public var tab: ExtTab?
        /// Other tabs that play media (`state.media_tabs`).
        public var mediaTabs: [ExtTab] = []
        public var lastSeen: Date
        public var focusChangedAt: Date
    }

    public let token: String
    public let appVersion: String
    public var bundledExtensionVersion: String
    public weak var delegate: ExtensionHubDelegate?
    public var send: ((Data, UUID) -> Void)?
    public var close: ((UUID, UInt16) -> Void)?

    private var open: Set<UUID> = []
    public private(set) var instances: [UUID: Instance] = [:]
    /// Last time an instance said a Chrome window has focus.
    public private(set) var lastFocusedReportAt: Date?
    private let clock: () -> Date

    public init(
        token: String, appVersion: String, bundledExtensionVersion: String, clock: @escaping () -> Date = Date.init
    ) {
        self.token = token
        self.appVersion = appVersion
        self.bundledExtensionVersion = bundledExtensionVersion
        self.clock = clock
    }

    /// Active tab of the focused Chrome window, from the most recent focused report.
    public var focusedTab: ExtTab? {
        instances.values.filter { $0.windowFocused && $0.tab != nil }.max { $0.focusChangedAt < $1.focusChangedAt }?.tab
    }

    /// Web subjects that play media but are not on screen: `media_tabs` of all instances, and `tab`
    /// when it plays media and is not the on-screen subject. One per subject key.
    public func mediaSubjects(onScreenKey: String?) -> [Subject] {
        var seen: Set<String> = onScreenKey.map { [$0] } ?? []
        var out: [Subject] = []
        let ordered = instances.values.sorted { $0.instanceID < $1.instanceID }
        for i in ordered {
            for t in i.mediaTabs + (i.tab.map { $0.mediaPlaying ? [$0] : [] } ?? []) {
                if seen.insert(t.subject.key).inserted { out.append(t.subject) }
            }
        }
        return out
    }

    public var newestVersion: String? {
        instances.values.map(\.version).max { $0.compare($1, options: .numeric) == .orderedAscending }
    }

    public func handle(_ event: ExtensionServer.Event) {
        switch event {
        case .opened(let id):
            open.insert(id)
        case .closed(let id):
            open.remove(id)
            if let i = instances.removeValue(forKey: id) {
                Log.info("extension \(i.instanceID) disconnected")
                delegate?.hubStateChanged()
            }
        case .message(let id, let data):
            receive(data, from: id)
        }
    }

    public func broadcast(_ m: ExtOutbound) {
        let data = m.encoded()
        for id in instances.keys { send?(data, id) }
    }

    func reply(_ m: ExtOutbound, to id: UUID) { send?(m.encoded(), id) }

    private func receive(_ data: Data, from id: UUID) {
        let msg: ExtInbound
        do {
            msg = try ExtInbound.decode(data)
        } catch {
            reply(.error(replyTo: nil, code: "invalid_message", message: "\(error)"), to: id)
            return
        }
        guard var inst = instances[id] else {
            hello(msg, from: id)
            return
        }
        let now = clock()
        inst.lastSeen = now
        switch msg {
        case .hello(let rid, _, _, _, _, _):
            reply(.error(replyTo: rid, code: "already_connected", message: "Hello was already sent."), to: id)
        case .heartbeat(let focused):
            setFocus(&inst, focused, now)
            instances[id] = inst
            delegate?.hubStateChanged()
        case .state(let focused, let tab, let media):
            inst.tab = tab
            inst.mediaTabs = media
            setFocus(&inst, focused, now, force: true)
            instances[id] = inst
            delegate?.hubStateChanged()
        case .check(let rid, let tabID, let subject):
            instances[id] = inst
            check(rid, tabID, subject, id)
        case .challengeResponse(let rid, _, let checkID, let subject, let choice):
            instances[id] = inst
            delegate?.hubChallengeResponse(subject: subject, checkID: checkID, choice: choice)
            reply(.ack(replyTo: rid), to: id)
        case .accessRequest(let rid, _, let requestID, let checkID, let subject, let message):
            instances[id] = inst
            accessRequest(rid, requestID ?? UUID().uuidString.lowercased(), subject, checkID, message, id)
        case .unknown(let type, let rid):
            instances[id] = inst
            reply(.error(replyTo: rid, code: "unknown_type", message: "Unknown message type \(type)."), to: id)
        }
    }

    private func setFocus(_ inst: inout Instance, _ focused: Bool, _ now: Date, force: Bool = false) {
        if focused != inst.windowFocused || force { inst.focusChangedAt = now }
        inst.windowFocused = focused
        if focused { lastFocusedReportAt = now }
    }

    private func hello(_ msg: ExtInbound, from id: UUID) {
        guard case .hello(let rid, let tok, _, let version, let instanceID, let chrome) = msg,
            tok == token || tok == ExtensionProtocol.policyToken
        else {
            Log.info("extension socket: bad hello")
            close?(id, ExtensionProtocol.closeBadToken)
            return
        }
        let now = clock()
        Log.info("extension \(instanceID) connected, version \(version), Chrome \(chrome ?? "?")")
        instances[id] = Instance(
            connection: id, instanceID: instanceID, version: version, chromeVersion: chrome, lastSeen: now,
            focusChangedAt: now)
        reply(
            .helloAck(
                replyTo: rid, appVersion: appVersion, extensionVersion: bundledExtensionVersion,
                paired: delegate?.hubPaired ?? false, pendingUIDelayMs: pendingUIDelayMs), to: id)
        delegate?.hubStateChanged()
    }

    public var pendingUIDelayMs = 400

    private func check(_ rid: String, _ tabID: Int, _ subject: Subject, _ id: UUID) {
        guard let delegate, delegate.hubPaired else {
            reply(.error(replyTo: rid, code: "not_paired", message: "The Mac app is not paired."), to: id)
            return
        }
        let key = subject.key
        Task { [weak self] in
            let d = await delegate.hubCheck(subject) { [weak self] in
                self?.reply(
                    .decision(
                        replyTo: nil, tabID: tabID, subjectKey: key, decision: .pending, reason: nil, source: nil,
                        checkID: nil), to: id)
            }
            guard let self else { return }
            guard let d else {
                self.reply(.error(replyTo: rid, code: "not_paired", message: "The Mac app is not paired."), to: id)
                return
            }
            self.reply(
                .decision(
                    replyTo: rid, tabID: tabID, subjectKey: key, decision: ExtDecision(rawValue: d.effective.rawValue)!,
                    reason: d.kidReason, source: d.source, checkID: d.checkID,
                    requestID: d.requestID, requestExpiresAt: d.requestExpiresAt), to: id)
        }
    }

    private func accessRequest(
        _ rid: String, _ requestID: String, _ subject: Subject, _ checkID: String?, _ message: String?, _ id: UUID
    ) {
        guard let delegate, delegate.hubPaired else {
            reply(.error(replyTo: rid, code: "not_paired", message: "The Mac app is not paired."), to: id)
            return
        }
        Task {
            do {
                let r = try await delegate.hubAccessRequest(
                    id: requestID, subject: subject, checkID: checkID, message: message)
                self.reply(
                    .accessRequestAck(replyTo: rid, requestID: r.requestID, status: r.status, expiresAt: r.expiresAt),
                    to: id)
            } catch {
                self.reply(
                    .error(replyTo: rid, code: "server_unreachable", message: "Could not reach the server."), to: id)
            }
        }
    }
}
