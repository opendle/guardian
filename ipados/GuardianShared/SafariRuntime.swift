import Foundation
import PCKit

/// Stream client abstraction so tests can inject a deterministic SSE driver.
@MainActor
public protocol StreamDriver: AnyObject {
    var onSignal: ((StreamClient.Signal) -> Void)? { get set }
    func start()
    func stop()
}

extension StreamClient: StreamDriver {}

/// Runtime for the Safari Web Extension native bridge on iPadOS.
/// Owns decision caching, usage segments, offline outbox, SSE stream, unlock bypass, and long-poll push.
@MainActor
public final class SafariRuntime {
    public static let shared = SafariRuntime()

    private struct PollWaiter {
        var continuation: CheckedContinuation<[ExtOutbound], Never>
        var timeoutTask: Task<Void, Never>?
    }

    public let container: SharedContainer
    public let appVersion: String
    public let clientVersion: String
    public let extensionVersion: String

    private let pairingStore: PairingStore
    private let configStore: JSONFileStore<DeviceConfig>
    private let outboxStore: JSONFileStore<Outbox>
    private let unlockStore: JSONFileStore<UnlockState>
    private let safariStatusStore: JSONFileStore<SafariExtensionStatus>
    private let apiFactory: (PairingRecord) -> APIClient
    private let streamFactory: @MainActor (APIClient) -> any StreamDriver
    private let clock: () -> Date
    private let now: () -> Date
    private let idleShutdownSeconds: TimeInterval

    public let decisions: DecisionService
    public private(set) var pairing: PairingRecord?
    public private(set) var config: DeviceConfig?
    public private(set) var unlock: UnlockState? {
        didSet { decisions.unlock = unlock }
    }
    public private(set) var streamConnected = false

    private var api: APIClient?
    private var stream: (any StreamDriver)?
    private var segments = SegmentBuilder()
    private var background = BackgroundSegments()
    private var outbox: Outbox

    private var sessionID = UUID().uuidString.lowercased()
    private var startedSent = false
    private var lastExtensionVersion: String?
    private var lastInstanceID: String?
    private var windowFocused = false
    private var activeTab: ExtTab?
    private var mediaTabs: [ExtTab] = []
    private var pendingRequests: [String: String] = [:]
    private var recheckSentFor: [String: Date] = [:]

    private var outboundQueue: [ExtOutbound] = []
    private var pollWaiters: [UUID: PollWaiter] = [:]
    private var pollWaiterOrder: [UUID] = []
    private static let maxQueuedEvents = 200

    private var ttlTimerTask: Task<Void, Never>?
    private var idleTimerTask: Task<Void, Never>?
    private var darwinObserver: DarwinNotifier.Observer?

    private var nextHeartbeatAt = Date.distantPast
    private var heartbeatInFlight = false
    private var uploading = false
    private var pendingUpload = false
    private var nextUploadAt = Date.distantPast
    private var uploadBackoff = Backoff.requests

    private var timing: Timing { config?.timing ?? Timing() }
    public var isPaired: Bool { pairing != nil }
    public var isUnlocked: Bool { unlock?.isActive(now: clock()) ?? false }
    public var queueLength: Int { outbox.count }
    public var isStreamRunning: Bool { stream != nil }

    public init(
        container: SharedContainer = .shared,
        appVersion: String = GuardianBundle.appVersion,
        clientVersion: String = GuardianBundle.clientVersion,
        extensionVersion: String = GuardianBundle.extensionVersion,
        apiFactory: @escaping (PairingRecord) -> APIClient = { record in
            APIClient(serverURL: record.serverURL, token: record.token, userAgent: GuardianBundle.userAgent)
        },
        streamFactory: @escaping @MainActor (APIClient) -> any StreamDriver = { StreamClient(api: $0) },
        clock: @escaping () -> Date = MonotonicClock.shared.now,
        now: @escaping () -> Date = Date.init,
        idleShutdownSeconds: TimeInterval = 90,
        observeDarwinNotifications: Bool = true
    ) {
        self.container = container
        self.appVersion = appVersion
        self.clientVersion = clientVersion
        self.extensionVersion = extensionVersion
        self.pairingStore = container.pairingStore
        self.configStore = container.configStore
        self.outboxStore = container.outboxStore
        self.unlockStore = container.unlockStore
        self.safariStatusStore = container.safariStatusStore
        self.apiFactory = apiFactory
        self.streamFactory = streamFactory
        self.clock = clock
        self.now = now
        self.idleShutdownSeconds = idleShutdownSeconds

        let saved = configStore.load()
        decisions = DecisionService(store: container.decisionsStore, timing: saved?.timing ?? Timing(), clock: clock)
        config = saved
        unlock = unlockStore.load()
        decisions.unlock = unlock
        var loadedOutbox = outboxStore.load() ?? Outbox()
        let beforePrune = loadedOutbox
        loadedOutbox.closeOrphanSegments()
        loadedOutbox.prune(now: now())
        outbox = loadedOutbox
        if loadedOutbox != beforePrune {
            outboxStore.save(loadedOutbox)
        }
        applyTiming()

        decisions.onUnpaired = { [weak self] in self?.handleUnpaired() }
        bindPairing(pairingStore.load(), resetOnChange: false)

        if observeDarwinNotifications {
            darwinObserver = DarwinNotifier.Observer(name: container.stateChangedNotificationName) { [weak self] in
                self?.reloadFromSharedContainer(pushRecheckOnChange: true)
            }
        }
    }

    // MARK: Native Bridge Entry Points

    /// Handles a raw `SFExtensionMessageKey` payload and returns a JSON-safe dictionary.
    public func handleNativeMessage(_ raw: Any?) async -> [String: Any] {
        guard let raw else {
            return NativeReply(
                reply: .error(replyTo: nil, code: "invalid_message", message: "Missing message."),
                events: drainEvents()
            ).dictionary()
        }
        do {
            let incoming = try NativeIncoming.decode(object: raw)
            return await handleIncoming(incoming).dictionary()
        } catch {
            return NativeReply(
                reply: .error(replyTo: nil, code: "invalid_message", message: "\(error)"),
                events: drainEvents()
            ).dictionary()
        }
    }

    /// Handles a JSON-encoded native message (`Sendable` entry point for `NSExtensionRequestHandling`).
    public func handleNativeMessageData(_ data: Data?) async -> Data {
        guard let data else {
            return NativeReply(
                reply: .error(replyTo: nil, code: "invalid_message", message: "Missing message."),
                events: drainEvents()
            ).encoded()
        }
        do {
            let incoming = try NativeIncoming.decode(data)
            return await handleIncoming(incoming).encoded()
        } catch {
            return NativeReply(
                reply: .error(replyTo: nil, code: "invalid_message", message: "\(error)"),
                events: drainEvents()
            ).encoded()
        }
    }

    public func handleIncoming(_ incoming: NativeIncoming) async -> NativeReply {
        touchActivity()
        switch incoming {
        case .poll(let timeoutMs):
            return await handlePoll(timeoutMs: timeoutMs)
        case .ext(let message):
            return await handleExtensionMessage(message)
        }
    }

    // MARK: Shared Container Reload

    /// Reloads pairing and unlock state from the App Group container after a Darwin notification or message.
    public func reloadFromSharedContainer(pushRecheckOnChange: Bool = true) {
        let latestPairing = pairingStore.load()
        let latestUnlock = unlockStore.load()

        var pairingChanged = false
        var needsRecheck = false
        if latestPairing != pairing {
            let hadPairing = pairing != nil
            bindPairing(latestPairing, resetOnChange: true)
            if latestPairing == nil {
                clearRuntimeState(clearStoredFiles: false)
                if hadPairing { pairingChanged = true }
            } else {
                pairingChanged = true
            }
        }

        if isPaired, latestUnlock != unlock {
            unlock = latestUnlock
            if isUnlocked { closeOpenSegments(at: now()) }
            recheckSentFor.removeAll()
            needsRecheck = true
        }

        if pushRecheckOnChange {
            if pairingChanged {
                pushEvent(
                    .helloAck(
                        replyTo: "",
                        appVersion: appVersion,
                        extensionVersion: extensionVersion,
                        paired: isPaired,
                        pendingUIDelayMs: Int(timing.pendingUIDelayMs)))
            } else if needsRecheck {
                pushEvent(.recheck(subjectKeys: nil, all: true))
            }
        }
    }

    /// Stops stream, timers, and pending poll waiters cleanly (for teardown in tests).
    public func shutdown() {
        idleTimerTask?.cancel()
        idleTimerTask = nil
        ttlTimerTask?.cancel()
        ttlTimerTask = nil
        stream?.stop()
        stream = nil
        streamConnected = false
        darwinObserver = nil
        for id in pollWaiterOrder {
            if let waiter = pollWaiters.removeValue(forKey: id) {
                waiter.timeoutTask?.cancel()
                waiter.continuation.resume(returning: [])
            }
        }
        pollWaiterOrder.removeAll()
    }

    // MARK: Poll & Outbound Queue

    private func handlePoll(timeoutMs: Int) async -> NativeReply {
        reloadFromSharedContainer(pushRecheckOnChange: true)
        checkUnlockExpiry()
        recheckExpiredKeys()
        if isPaired { ensureStreamStarted() }

        let clamped = NativeIncoming.clampPollTimeout(timeoutMs)
        if !outboundQueue.isEmpty {
            return NativeReply(reply: nil, events: drainEvents())
        }

        let waiterID = UUID()
        let events = await withCheckedContinuation { (continuation: CheckedContinuation<[ExtOutbound], Never>) in
            let timeoutTask = Task { @MainActor [weak self] in
                try? await Task.sleep(for: .milliseconds(clamped))
                self?.finishPollWaiter(waiterID, deliverQueued: true)
            }
            pollWaiters[waiterID] = PollWaiter(continuation: continuation, timeoutTask: timeoutTask)
            pollWaiterOrder.append(waiterID)
        }
        return NativeReply(reply: nil, events: events)
    }

    private func pushEvent(_ event: ExtOutbound) {
        outboundQueue.append(event)
        if outboundQueue.count > Self.maxQueuedEvents {
            outboundQueue.removeFirst(outboundQueue.count - Self.maxQueuedEvents)
        }
        while let nextID = pollWaiterOrder.first {
            if pollWaiters[nextID] != nil {
                finishPollWaiter(nextID, deliverQueued: true)
                return
            }
            pollWaiterOrder.removeFirst()
        }
    }

    private func finishPollWaiter(_ id: UUID, deliverQueued: Bool) {
        guard let waiter = pollWaiters.removeValue(forKey: id) else { return }
        pollWaiterOrder.removeAll { $0 == id }
        waiter.timeoutTask?.cancel()
        let events = deliverQueued ? drainEvents() : []
        waiter.continuation.resume(returning: events)
    }

    private func drainEvents() -> [ExtOutbound] {
        guard !outboundQueue.isEmpty else { return [] }
        let items = outboundQueue
        outboundQueue.removeAll(keepingCapacity: true)
        return items
    }

    // MARK: Extension Messages

    private func handleExtensionMessage(_ msg: ExtInbound) async -> NativeReply {
        switch msg {
        case .hello(let id, _, _, let extVersion, let instanceID, _):
            lastExtensionVersion = extVersion
            lastInstanceID = instanceID
            reloadFromSharedContainer(pushRecheckOnChange: true)
            recordSafariStatus()
            if isPaired {
                ensureStreamStarted()
                enqueueStartedIfNeeded()
                Task { @MainActor [weak self] in
                    guard let self else { return }
                    await self.refreshConfig()
                    self.kickUpload()
                }
            }
            let ack = ExtOutbound.helloAck(
                replyTo: id,
                appVersion: appVersion,
                extensionVersion: extensionVersion,
                paired: isPaired,
                pendingUIDelayMs: Int(timing.pendingUIDelayMs))
            return NativeReply(reply: ack, events: drainEvents())

        case .heartbeat(let focused):
            windowFocused = focused
            recordSafariStatus()
            reloadFromSharedContainer(pushRecheckOnChange: true)
            checkUnlockExpiry()
            recheckExpiredKeys()
            if isPaired {
                ensureStreamStarted()
                if !isUnlocked {
                    flushDueSegments(at: now())
                }
                sendHeartbeatIfDue()
                uploadIfDue()
            }
            return NativeReply(reply: nil, events: drainEvents())

        case .state(let focused, let tab, let media):
            windowFocused = focused
            activeTab = tab
            mediaTabs = media
            recordSafariStatus()
            reloadFromSharedContainer(pushRecheckOnChange: true)
            checkUnlockExpiry()
            if isPaired {
                ensureStreamStarted()
                updateUsageSegments(at: now())
                scheduleTTLRecheck()
            }
            return NativeReply(reply: nil, events: drainEvents())

        case .check(let id, let tabID, let subject):
            reloadFromSharedContainer(pushRecheckOnChange: true)
            guard isPaired else {
                return NativeReply(
                    reply: .error(replyTo: id, code: "not_paired", message: "Guardian is not paired."),
                    events: drainEvents())
            }
            ensureStreamStarted()
            checkUnlockExpiry()
            let key = subject.key
            let decision = await decisions.decide(subject) { [weak self] in
                self?.pushEvent(
                    .decision(
                        replyTo: nil, tabID: tabID, subjectKey: key, decision: .pending, reason: nil, source: nil,
                        checkID: nil))
            }
            guard isPaired else {
                return NativeReply(
                    reply: .error(replyTo: id, code: "not_paired", message: "Guardian is not paired."),
                    events: drainEvents())
            }
            if decision.effective == .block, let reqID = decision.requestID {
                pendingRequests[reqID] = key
            }
            updateUsageSegments(at: now())
            scheduleTTLRecheck()
            let extDecision = ExtDecision(rawValue: decision.effective.rawValue) ?? .challenge
            return NativeReply(
                reply: .decision(
                    replyTo: id,
                    tabID: tabID,
                    subjectKey: key,
                    decision: extDecision,
                    reason: decision.kidReason,
                    source: decision.source,
                    checkID: decision.checkID,
                    requestID: decision.requestID,
                    requestExpiresAt: decision.requestExpiresAt),
                events: drainEvents())

        case .challengeResponse(let id, _, let checkID, let subject, let choice):
            reloadFromSharedContainer(pushRecheckOnChange: true)
            guard isPaired else {
                return NativeReply(
                    reply: .error(replyTo: id, code: "not_paired", message: "Guardian is not paired."),
                    events: drainEvents())
            }
            if choice == .continue {
                decisions.markContinued(subject.key)
                updateUsageSegments(at: now())
            }
            postChallengeResponse(subject: subject, checkID: checkID, choice: choice)
            return NativeReply(reply: .ack(replyTo: id), events: drainEvents())

        case .accessRequest(let id, _, let requestID, let checkID, let subject, let message):
            reloadFromSharedContainer(pushRecheckOnChange: true)
            guard isPaired, let api else {
                return NativeReply(
                    reply: .error(replyTo: id, code: "not_paired", message: "Guardian is not paired."),
                    events: drainEvents())
            }
            let req = AccessRequestCreate(
                id: requestID ?? UUID().uuidString.lowercased(), checkID: checkID, subject: subject, message: message)
            do {
                let created = try await api.createAccessRequest(req)
                pendingRequests[created.requestID] = subject.key
                return NativeReply(
                    reply: .accessRequestAck(
                        replyTo: id, requestID: created.requestID, status: created.status, expiresAt: created.expiresAt),
                    events: drainEvents())
            } catch APIError.unpaired {
                handleUnpaired()
                return NativeReply(
                    reply: .error(replyTo: id, code: "not_paired", message: "Guardian is not paired."),
                    events: drainEvents())
            } catch {
                return NativeReply(
                    reply: .error(replyTo: id, code: "server_unreachable", message: "Could not reach the server."),
                    events: drainEvents())
            }

        case .unknown(let type, let id):
            return NativeReply(
                reply: .error(replyTo: id, code: "unknown_type", message: "Unknown message type \(type)."),
                events: drainEvents())
        }
    }

    // MARK: Pairing & Stream

    private func bindPairing(_ record: PairingRecord?, resetOnChange: Bool) {
        let changed = record != pairing
        pairing = record
        guard let record else {
            api = nil
            decisions.api = nil
            return
        }
        let client = apiFactory(record)
        api = client
        decisions.api = client
        if changed, resetOnChange {
            stream?.stop()
            stream = nil
            streamConnected = false
            startedSent = false
            decisions.invalidate(keys: [], all: true)
            nextHeartbeatAt = .distantPast
            nextUploadAt = .distantPast
            uploadBackoff.reset()
        }
    }

    private func ensureStreamStarted() {
        guard isPaired, let api, stream == nil else { return }
        let driver = streamFactory(api)
        driver.onSignal = { [weak self] signal in self?.handleStreamSignal(signal) }
        driver.start()
        stream = driver
    }

    private func handleStreamSignal(_ signal: StreamClient.Signal) {
        switch signal {
        case .connected:
            streamConnected = true
            Task { @MainActor [weak self] in await self?.refreshConfig() }
        case .disconnected:
            streamConnected = false
        case .event(let event):
            handleStreamEvent(event)
        }
    }

    private func handleStreamEvent(_ event: StreamEvent) {
        switch event {
        case .hello(let version, _):
            if version != config?.configVersion {
                Task { @MainActor [weak self] in await self?.refreshConfig() }
            }
            decisions.invalidate(keys: [], all: true)
            recheckSentFor.removeAll()
            pushEvent(.recheck(subjectKeys: nil, all: true))
            refreshPendingRequests()

        case .invalidateCache(let keys, let all):
            decisions.invalidate(keys: keys, all: all)
            if all {
                recheckSentFor.removeAll()
            } else {
                for key in keys { recheckSentFor.removeValue(forKey: key) }
            }
            pushEvent(.recheck(subjectKeys: all ? nil : keys, all: all))

        case .configChanged:
            Task { @MainActor [weak self] in await self?.refreshConfig() }

        case .requestResolved(let status):
            resolveRequest(status)

        case .unpaired:
            handleUnpaired()

        case .message, .messageDismissed, .unknown:
            break
        }
    }

    private func resolveRequest(_ status: AccessRequestStatus) {
        if status.grant?.scope.kind == "unlock" {
            if status.status == .approved, let endsAt = status.grant?.endsAt, endsAt > clock() {
                setUnlock(UnlockState(startedAt: clock(), until: endsAt))
            }
            return
        }
        if status.grant?.scope.kind == "unpair" {
            if status.status == .approved { handleUnpaired() }
            return
        }

        let trackedKey = pendingRequests.removeValue(forKey: status.requestID)
        if status.status == .approved {
            if let key = trackedKey, status.grant?.scope.kind == "subject" {
                decisions.invalidate(keys: [key], all: false)
                recheckSentFor.removeValue(forKey: key)
            } else {
                decisions.invalidate(keys: [], all: true)
                recheckSentFor.removeAll()
            }
        }
        pushEvent(.requestResolved(status))
    }

    private func refreshPendingRequests() {
        guard let api else { return }
        let ids = Array(pendingRequests.keys)
        for id in ids {
            Task { @MainActor [weak self] in
                guard let self else { return }
                if let status = try? await api.accessRequest(id), status.status != .pending {
                    self.resolveRequest(status)
                }
            }
        }
    }

    private func handleUnpaired() {
        guard pairing != nil else { return }
        Log.info("device unpaired by the server")
        pairingStore.clear()
        clearRuntimeState(clearStoredFiles: true)
        DarwinNotifier.post(container.stateChangedNotificationName)
        pushEvent(
            .helloAck(
                replyTo: "",
                appVersion: appVersion,
                extensionVersion: extensionVersion,
                paired: false,
                pendingUIDelayMs: Int(timing.pendingUIDelayMs)))
    }

    private func clearRuntimeState(clearStoredFiles: Bool) {
        stream?.stop()
        stream = nil
        streamConnected = false
        ttlTimerTask?.cancel()
        ttlTimerTask = nil
        api = nil
        decisions.api = nil
        decisions.reset()
        pairing = nil
        config = nil
        unlock = nil
        startedSent = false
        pendingRequests = [:]
        recheckSentFor = [:]
        segments = SegmentBuilder()
        background = BackgroundSegments()
        outbox.removeAll()
        if clearStoredFiles {
            configStore.delete()
            unlockStore.delete()
            outboxStore.delete()
        } else {
            saveOutbox()
        }
    }

    // MARK: Config, Lifecycle & Unlock

    private func refreshConfig() async {
        guard let api else { return }
        do {
            let latest = try await api.config()
            guard pairing?.deviceID == latest.device.id, latest.configVersion >= (config?.configVersion ?? 0) else {
                return
            }
            config = latest
            configStore.save(latest)
            applyTiming()
            setUnlock(latest.updatedUnlock(unlock, now: clock()))
            if latest.kid.name != pairing?.kidName || latest.device.name != pairing?.deviceName {
                pairingStore.update(kidName: latest.kid.name, deviceName: latest.device.name)
                pairing?.kidName = latest.kid.name
                pairing?.deviceName = latest.device.name
                DarwinNotifier.post(container.stateChangedNotificationName)
            }
        } catch APIError.unpaired {
            handleUnpaired()
        } catch {
            Log.info("config: \(error)")
        }
    }

    private func applyTiming() {
        decisions.timing = timing
        decisions.offlineDefault = config?.offlineDefaultAction ?? .challenge
    }

    private func enqueueStartedIfNeeded() {
        guard !startedSent else { return }
        startedSent = true
        let started = StartedData(
            clientVersion: clientVersion,
            osVersion: GuardianBundle.osVersion,
            bootTime: GuardianBundle.bootTime,
            previousRun: .init(sessionID: nil, lastAliveAt: nil, cleanExit: true))
        let data = (try? JSONValue(encoding: started)) ?? [:]
        enqueue(DeviceEvent(type: .started, at: now(), sessionID: sessionID, data: data))
        kickUpload()
    }

    private func checkUnlockExpiry() {
        guard unlock != nil, !isUnlocked else { return }
        setUnlock(nil)
    }

    private func setUnlock(_ next: UnlockState?) {
        guard next != unlock else { return }
        unlock = next
        if let next {
            unlockStore.save(next)
            closeOpenSegments(at: now())
        } else {
            unlockStore.delete()
        }
        recheckSentFor.removeAll()
        DarwinNotifier.post(container.stateChangedNotificationName)
        pushEvent(.recheck(subjectKeys: nil, all: true))
    }

    private func validSubject(_ subject: Subject?) -> Subject? {
        guard let subject else { return nil }
        switch subject.kind {
        case .web: return (subject.url ?? "").isEmpty ? nil : subject
        case .app: return (subject.bundleID ?? "").isEmpty ? nil : subject
        }
    }

    private func recordSafariStatus() {
        let activeKey = windowFocused ? validSubject(activeTab?.subject)?.key : nil
        let status = SafariExtensionStatus(
            extensionVersion: lastExtensionVersion ?? extensionVersion,
            instanceID: lastInstanceID,
            lastSeenAt: now(),
            windowFocused: windowFocused,
            activeSubjectKey: activeKey)
        safariStatusStore.save(status)
    }

    // MARK: TTL Recheck & Idle Shutdown

    private func activeSubjectKeys() -> Set<String> {
        var keys = Set(mediaTabs.map(\.subject.key))
        if let tab = activeTab {
            if windowFocused || tab.mediaPlaying {
                keys.insert(tab.subject.key)
            }
        }
        return keys
    }

    private func recheckExpiredKeys() {
        guard !isUnlocked else { return }
        let keys = activeSubjectKeys()
        var nextSent: [String: Date] = [:]
        var due: [String] = []
        let current = decisions.now
        for key in keys {
            guard let exp = decisions.expiresAt(key) else { continue }
            nextSent[key] = recheckSentFor[key]
            if exp <= current, recheckSentFor[key] != exp {
                nextSent[key] = exp
                due.append(key)
            }
        }
        recheckSentFor = nextSent
        if !due.isEmpty {
            pushEvent(.recheck(subjectKeys: due.sorted(), all: false))
        }
    }

    private func scheduleTTLRecheck() {
        ttlTimerTask?.cancel()
        ttlTimerTask = nil
        guard isPaired, !isUnlocked else { return }
        recheckExpiredKeys()
        let current = decisions.now
        var earliest: Date?
        for key in activeSubjectKeys() {
            guard let exp = decisions.expiresAt(key), exp > current else { continue }
            if let existing = earliest {
                if exp < existing { earliest = exp }
            } else {
                earliest = exp
            }
        }
        guard let nextExpiry = earliest else { return }
        let delay = max(0.05, nextExpiry.timeIntervalSince(current))
        ttlTimerTask = Task { @MainActor [weak self] in
            try? await Task.sleep(for: .seconds(delay))
            guard !Task.isCancelled, let self else { return }
            self.recheckExpiredKeys()
            self.scheduleTTLRecheck()
        }
    }

    private func touchActivity() {
        idleTimerTask?.cancel()
        let timeout = idleShutdownSeconds
        idleTimerTask = Task { @MainActor [weak self] in
            try? await Task.sleep(for: .seconds(timeout))
            guard !Task.isCancelled, let self else { return }
            self.suspendForIdle()
        }
    }

    private func suspendForIdle() {
        stream?.stop()
        stream = nil
        streamConnected = false
        ttlTimerTask?.cancel()
        ttlTimerTask = nil
        closeOpenSegments(at: now())
    }

    // MARK: Usage Segments, Heartbeats & Uploads

    private func visibleSubject(_ subject: Subject?) -> Subject? {
        guard let subject = validSubject(subject), !decisions.coversPage(subject.key) else { return nil }
        return subject
    }

    private func updateUsageSegments(at timestamp: Date) {
        if isUnlocked {
            closeOpenSegments(at: timestamp)
            return
        }
        let activeSubject = windowFocused ? visibleSubject(activeTab?.subject) : nil
        let activeMedia = activeSubject != nil ? (activeTab?.mediaPlaying ?? false) : false
        var added = false
        for seg in segments.update(subject: activeSubject, now: timestamp, endAt: timestamp, mediaPlaying: activeMedia)
        {
            enqueue(seg)
            added = true
        }
        if let flushed = segments.flushIfDue(now: timestamp, interval: timing.segmentFlushSeconds) {
            enqueue(flushed)
            added = true
        }
        let bgSubjects = currentBackgroundSubjects(excluding: activeSubject?.key)
        for seg in background.update(subjects: bgSubjects, now: timestamp, flushInterval: timing.segmentFlushSeconds) {
            enqueue(seg)
            added = true
        }
        if added {
            kickUpload()
        } else {
            uploadIfDue()
        }
    }

    private func flushDueSegments(at timestamp: Date) {
        var added = false
        if let flushed = segments.flushIfDue(now: timestamp, interval: timing.segmentFlushSeconds) {
            enqueue(flushed)
            added = true
        }
        let activeKey = windowFocused ? activeTab?.subject.key : nil
        let bgSubjects = currentBackgroundSubjects(excluding: activeKey)
        for seg in background.update(subjects: bgSubjects, now: timestamp, flushInterval: timing.segmentFlushSeconds) {
            enqueue(seg)
            added = true
        }
        if added { kickUpload() }
    }

    private func currentBackgroundSubjects(excluding activeKey: String?) -> [Subject] {
        var seen: Set<String> = activeKey.map { [$0] } ?? []
        var list: [Subject] = []
        for tab in mediaTabs {
            guard let subject = visibleSubject(tab.subject), seen.insert(subject.key).inserted else { continue }
            list.append(subject)
        }
        if !windowFocused, let tab = activeTab, tab.mediaPlaying, let subject = visibleSubject(tab.subject),
            seen.insert(subject.key).inserted
        {
            list.append(subject)
        }
        return list
    }

    private func closeOpenSegments(at timestamp: Date) {
        var added = false
        if let seg = segments.close(at: timestamp) {
            enqueue(seg)
            added = true
        }
        for seg in background.close(at: timestamp) {
            enqueue(seg)
            added = true
        }
        if added { kickUpload() }
    }

    private func enqueue(_ event: DeviceEvent) {
        outbox.add(event)
        saveOutbox()
    }

    private func enqueue(_ segment: UsageSegment) {
        outbox.add(segment)
        saveOutbox()
    }

    private func saveOutbox() {
        outboxStore.save(outbox)
    }

    private func kickUpload() {
        nextUploadAt = .distantPast
        if uploading {
            pendingUpload = true
            return
        }
        uploadIfDue()
    }

    private func uploadIfDue() {
        guard !uploading, outbox.count > 0, let api, now() >= nextUploadAt else { return }
        uploading = true
        pendingUpload = false
        Task { @MainActor [weak self] in
            guard let self else { return }
            defer {
                self.uploading = false
                if self.pendingUpload {
                    self.pendingUpload = false
                    self.kickUpload()
                }
            }
            do {
                while true {
                    let eventBatch = self.outbox.eventBatch()
                    if !eventBatch.isEmpty {
                        _ = try await api.events(
                            EventsRequest(sentAt: self.now(), events: eventBatch.map(\.value)))
                        self.outbox.sent(events: eventBatch)
                        self.saveOutbox()
                        continue
                    }
                    let segBatch = self.outbox.segmentBatch()
                    if segBatch.isEmpty { break }
                    _ = try await api.usage(
                        UsageRequest(sentAt: self.now(), segments: segBatch.map(\.value)))
                    self.outbox.sent(segments: segBatch)
                    self.saveOutbox()
                    if segBatch.count < Outbox.batchSize { break }
                }
                self.uploadBackoff.reset()
                self.nextUploadAt = self.now() + self.timing.segmentFlushSeconds
            } catch APIError.unpaired {
                self.handleUnpaired()
            } catch {
                var delay = self.uploadBackoff.next()
                if case APIError.http(_, _, _, let retry?) = error { delay = max(delay, retry) }
                self.nextUploadAt = self.now() + delay
                Log.info("upload failed, retry in \(Int(delay)) s: \(error)")
            }
        }
    }

    private func sendHeartbeatIfDue() {
        let current = now()
        guard let api, !heartbeatInFlight, current >= nextHeartbeatAt else { return }
        heartbeatInFlight = true
        nextHeartbeatAt = current + timing.heartbeatSeconds
        let subjectKey = isUnlocked ? nil : (windowFocused ? visibleSubject(activeTab?.subject)?.key : nil)
        let req = HeartbeatRequest(
            sentAt: current,
            sessionID: sessionID,
            state: .init(
                screen: .active,
                idle: false,
                subjectKey: subjectKey,
                extension: .init(status: .ok, version: lastExtensionVersion ?? extensionVersion, instances: 1),
                queueLength: outbox.count))
        Task { @MainActor [weak self] in
            guard let self else { return }
            defer { self.heartbeatInFlight = false }
            do {
                let res = try await api.heartbeat(req)
                if res.configVersion != self.config?.configVersion {
                    await self.refreshConfig()
                }
            } catch APIError.unpaired {
                self.handleUnpaired()
            } catch {
                Log.info("heartbeat: \(error)")
            }
        }
    }

    private func postChallengeResponse(subject: Subject, checkID: String?, choice: ChallengeChoice) {
        guard let api else { return }
        let at = now()
        let req = ChallengeResponseRequest(
            id: UUID().uuidString.lowercased(), checkID: checkID, subject: subject, choice: choice, at: at, sentAt: at)
        Task { @MainActor [weak self] in
            var backoff = Backoff.requests
            for _ in 0..<6 {
                do {
                    var body = req
                    body.sentAt = self?.now() ?? Date()
                    try await api.challengeResponse(body)
                    return
                } catch APIError.unpaired {
                    self?.handleUnpaired()
                    return
                } catch let e as APIError where !e.isRetryable {
                    return
                } catch {
                    try? await Task.sleep(for: .seconds(backoff.next()))
                }
            }
        }
    }
}
