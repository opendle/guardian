import AppKit
import PCKit

/// Runtime of the paired client: tracking, decisions, enforcement, uploads, stream, extension.
@MainActor
final class Agent {
    let env = AppEnvironment.current
    let monitor = SystemMonitor()
    let lifecycle: Lifecycle
    let decisions: DecisionService
    let overlay = OverlayController()
    let messagePanel = MessagePanelController()
    let hub: ExtensionHub
    private var server: ExtensionServer?

    private(set) var pairing: Pairing?
    private var api: APIClient?
    private var stream: StreamClient?
    private(set) var config: DeviceConfig?
    private let configStore: JSONFileStore<DeviceConfig>
    private var timing: Timing { config?.timing ?? Timing() }
    private(set) var streamConnected = false

    private var outbox: Outbox
    private let outboxStore: JSONFileStore<Outbox>
    private var segments = SegmentBuilder()
    private var background = BackgroundSegments()
    private var backgroundChecking: Set<String> = []
    private var quitAskedAt: [pid_t: Date] = [:]
    private var uploading = false
    private var nextUploadAt = Date.distantPast
    private var uploadBackoff = Backoff.requests
    private var nextHeartbeatAt = Date.distantPast
    private var heartbeatInFlight = false
    private var startedSent = false
    private var tickTimer: Timer?

    // Current state for heartbeats.
    private var screen: ScreenState = .active
    private var idle = false
    private var onScreenKey: String?

    // App enforcement.
    private struct Target: Equatable {
        var key: String
        var subject: Subject
        var pid: pid_t
        var info: TargetInfo
    }
    private var target: Target?
    private var shown: Decision?
    private var checking: String?
    private var requests: [String: AccessRequestInfo] = [:]

    struct AccessRequestInfo {
        var requestID: String
        var subjectKey: String
        var phase: RequestPhase
        /// Device-protocol `id` of a failed send: a retry sends it again, so the server makes one request.
        var clientID: String? = nil
    }

    // Extension health.
    private var extensionHealth = ExtensionHealth()
    private var extensionSnoozedUntil = Date.distantPast
    private var recheckSentFor: [String: Date] = [:]
    let extensionToken: String

    // Parent unlock code: no enforcement and no usage while active.
    private(set) var unlock: UnlockState?
    private let unlockStore: JSONFileStore<UnlockState>
    var isUnlocked: Bool { unlock?.isActive(now: MonotonicClock.shared.now()) ?? false }

    static let unlockBundleID = "guardian.unlock"
    static let unlockSubject = Subject.app(bundleID: unlockBundleID, name: "Full Unlock")
    static let unpairBundleID = "guardian.unpair"
    static let unpairSubject = Subject.app(bundleID: unpairBundleID, name: "Unpair Mac")

    var onUnpaired: (() -> Void)?
    var onStateChange: (() -> Void)?
    var onUnlockRequestChanged: ((AccessRequestState) -> Void)?
    var onUnpairRequestChanged: ((AccessRequestState) -> Void)?
    private var stopHint = StopReasonHint()

    /// A notice that the app will exit soon for this reason (power off, update).
    func noteStopReason(_ r: StopReason) { stopHint.note(r, at: MonotonicClock.uptime()) }

    init() {
        lifecycle = Lifecycle(env: env)
        configStore = JSONFileStore(url: env.file("config.json"))
        outboxStore = JSONFileStore(url: env.file("outbox.json"))
        unlockStore = JSONFileStore(url: env.file("unlock.json"))
        unlock = unlockStore.load()
        var o = outboxStore.load() ?? Outbox()
        o.closeOrphanSegments()
        o.prune(now: Date())
        outbox = o
        let savedConfig = configStore.load()
        config = savedConfig
        decisions = DecisionService(
            store: JSONFileStore(url: env.file("decisions.json")), timing: savedConfig?.timing ?? Timing())
        decisions.unlock = unlock

        let installer = ExtensionInstaller(bundled: env.bundledExtensionDir, installDir: env.extensionDir)
        do {
            extensionToken = try installer.install(port: Int(env.port), channel: env.channel)
        } catch {
            Log.error("extension install failed: \(error)")
            extensionToken = installer.readConfig()?.token ?? ExtensionInstaller.makeToken()
        }
        hub = ExtensionHub(
            token: extensionToken, appVersion: env.appVersion,
            bundledExtensionVersion: installer.bundledVersion ?? installer.installedVersion ?? env.appVersion)
        hub.delegate = self
        applyTiming()

        decisions.onUnpaired = { [weak self] in self?.handleUnpaired() }
        monitor.onChange = { [weak self] in self?.tick() }
        monitor.onSleep = { [weak self] done in
            guard let self else { return done() }
            self.systemWillSleep(done: holdOnce(timeout: 3, release: done))
        }
        monitor.onWake = { [weak self] in self?.systemDidWake() }
        monitor.onPowerOff = { [weak self] in self?.noteStopReason(.shutdown) }
        monitor.onClockChange = { [weak self] in
            Log.info("system clock changed")
            self?.invalidate(keys: [], all: true)
        }
        wireOverlay()
        wireMessages()
    }

    // MARK: Start and stop

    func startExtensionServer() {
        let hub = self.hub
        let server = ExtensionServer(policy: env.originPolicy) { e in hub.handle(e) }
        hub.send = { [weak server] data, id in server?.send(data, to: id) }
        hub.close = { [weak server] id, code in server?.close(id, code: code) }
        self.server = server
        Task {
            do {
                _ = try await server.start(port: env.port)
                Log.info("extension socket on 127.0.0.1:\(env.port)")
            } catch {
                Log.error("extension socket: \(error)")
            }
        }
    }

    func start(with pairing: Pairing) {
        self.pairing = pairing
        let api = APIClient(serverURL: pairing.serverURL, token: pairing.token, userAgent: env.userAgent)
        self.api = api
        decisions.api = api
        Task {
            await refreshConfig()
            enqueueStarted()
            uploadRunningAppIcons()
        }
        let stream = StreamClient(api: api)
        stream.onSignal = { [weak self] s in self?.handle(s) }
        stream.start()
        self.stream = stream
        if tickTimer == nil {
            let t = Timer(timeInterval: 1, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.tick() } }
            t.tolerance = 0.2
            RunLoop.main.add(t, forMode: .common)
            tickTimer = t
        }
        hub.broadcast(.recheck(subjectKeys: nil, all: true))
        tick()
    }

    private func enqueueStarted() {
        guard !startedSent else { return }
        startedSent = true
        let data = (try? JSONValue(encoding: lifecycle.startedData(appVersion: env.clientVersion))) ?? [:]
        // Lifecycle events go before older segments: the outbox sorts events by time and sends them first.
        enqueue(DeviceEvent(type: .started, at: Date(), sessionID: lifecycle.sessionID, data: data))
        kickUpload()
    }

    /// Sends `stopping` with a short timeout and keeps it queued if that fails.
    func stop(reason: StopReason) async {
        // The quit Apple event knows logout vs shutdown; a power-off notice only says the session ends.
        let reason = stopHint.resolve(reason, at: MonotonicClock.uptime())
        if let c = segments.close(at: Date()) { outbox.add(c) }
        for c in background.close(at: Date()) { outbox.add(c) }
        overlay.hide()
        messagePanel.dismiss(messageID: nil)
        guard pairing != nil, let api else {
            saveOutbox()
            lifecycle.cleanExit()
            return
        }
        let event = DeviceEvent(
            type: .stopping, at: Date(), sessionID: lifecycle.sessionID, data: ["reason": .string(reason.rawValue)])
        outbox.add(event)
        saveOutbox()
        let req = EventsRequest(sentAt: Date(), events: outbox.eventBatch().map(\.value))
        if (try? await api.events(req, timeout: 2)) != nil {
            outbox.sent(events: outbox.eventBatch())
            saveOutbox()
        }
        lifecycle.cleanExit()
    }

    // MARK: Pairing

    func requestUnpair(id: String) async throws -> AccessRequestCreated {
        guard let api else { throw APIError.transport("not paired") }
        let req = AccessRequestCreate(id: id, checkID: nil, subject: Self.unpairSubject, message: nil)
        let r = try await api.createAccessRequest(req)
        requests[Self.unpairSubject.key] = AccessRequestInfo(
            requestID: r.requestID, subjectKey: Self.unpairSubject.key, phase: phase(r.status))
        return r
    }

    private func handleUnpaired() {
        guard pairing != nil else { return }
        Log.info("device unpaired by the server")
        resetPairing()
    }

    private func resetPairing() {
        stream?.stop()
        stream = nil
        api = nil
        decisions.api = nil
        decisions.reset()
        pairing = nil
        config = nil
        configStore.delete()
        outbox.removeAll()
        saveOutbox()
        segments = SegmentBuilder()
        background = BackgroundSegments()
        requests = [:]
        target = nil
        shown = nil
        unlock = nil
        unlockStore.delete()
        startedSent = false
        overlay.hide()
        messagePanel.dismiss(messageID: nil)
        tickTimer?.invalidate()
        tickTimer = nil
        PairingStore.clear()
        hub.broadcast(.recheck(subjectKeys: nil, all: true))
        onUnpaired?()
        onStateChange?()
    }

    // MARK: Config and stream

    private func refreshConfig() async {
        guard let api else { return }
        do {
            let c = try await api.config()
            guard pairing?.deviceID == c.device.id, c.configVersion >= (config?.configVersion ?? 0) else { return }
            config = c
            configStore.save(c)
            applyTiming()
            let next = c.updatedUnlock(unlock, now: decisions.now)
            if next != unlock { setUnlock(next) }
            if c.kid.name != pairing?.kidName || c.device.name != pairing?.deviceName {
                PairingStore.update(kidName: c.kid.name, deviceName: c.device.name)
                pairing?.kidName = c.kid.name
                pairing?.deviceName = c.device.name
            }
            onStateChange?()
        } catch APIError.unpaired {
            handleUnpaired()
        } catch {
            Log.info("config: \(error)")
        }
    }

    private func applyTiming() {
        decisions.timing = timing
        decisions.offlineDefault = config?.offlineDefaultAction ?? .challenge
        hub.pendingUIDelayMs = Int(timing.pendingUIDelayMs)
    }

    private func handle(_ signal: StreamClient.Signal) {
        switch signal {
        case .connected:
            streamConnected = true
            onStateChange?()
            Task { await refreshConfig() }
        case .disconnected:
            streamConnected = false
            onStateChange?()
        case .event(let e):
            handle(e)
        }
    }

    private func handle(_ e: StreamEvent) {
        switch e {
        case .hello(let version, _):
            if version != config?.configVersion { Task { await refreshConfig() } }
            invalidate(keys: [], all: true)
            refreshPendingRequests()
        case .invalidateCache(let keys, let all):
            invalidate(keys: keys, all: all)
        case .configChanged:
            Task { await refreshConfig() }
        case .requestResolved(let status):
            resolve(status)
        case .message(let msg):
            showParentMessage(msg)
        case .messageDismissed(let id):
            dismissParentMessage(id)
        case .unpaired:
            handleUnpaired()
        case .unknown:
            break
        }
    }

    // MARK: Parent messages

    var activeMessage: KidMessage? { messagePanel.model.message }

    func showActiveMessage() {
        messagePanel.bringToFront()
    }

    private func wireMessages() {
        let m = messagePanel.model
        m.onAcknowledge = { [weak self] id in self?.acknowledgeMessage(id) }
        m.onReply = { [weak self] id, text in self?.replyToMessage(id, text: text) }
    }

    private func showParentMessage(_ msg: KidMessage) {
        Log.info("parent message from \(msg.senderName)")
        let screen = target.flatMap { monitor.screen(for: $0.pid) }
        messagePanel.show(msg, on: screen)
        onStateChange?()
    }

    private func dismissParentMessage(_ id: String) {
        // Keep the brief "Reply sent" confirmation visible on the device that sent it.
        if messagePanel.model.message?.id == id,
            messagePanel.model.phase == .sending || messagePanel.model.phase == .sent
        {
            return
        }
        messagePanel.dismiss(messageID: id)
        onStateChange?()
    }

    private func acknowledgeMessage(_ id: String) {
        messagePanel.dismiss(messageID: id)
        onStateChange?()
        guard let api else { return }
        Task {
            var backoff = Backoff.requests
            for _ in 0..<5 {
                do {
                    _ = try await api.respondToMessage(id, MessageRespondRequest(action: .ack))
                    return
                } catch APIError.unpaired {
                    handleUnpaired()
                    return
                } catch let e as APIError where !e.isRetryable {
                    return
                } catch {
                    try? await Task.sleep(for: .seconds(backoff.next()))
                }
            }
        }
    }

    private func replyToMessage(_ id: String, text: String) {
        guard let api else {
            messagePanel.model.phase = .failed
            return
        }
        messagePanel.model.phase = .sending
        Task {
            do {
                _ = try await api.respondToMessage(id, MessageRespondRequest(action: .reply, body: text))
                guard messagePanel.model.message?.id == id else { return }
                messagePanel.model.phase = .sent
                try? await Task.sleep(for: .milliseconds(1100))
                guard messagePanel.model.message?.id == id else { return }
                messagePanel.dismiss(messageID: id)
                onStateChange?()
            } catch APIError.unpaired {
                handleUnpaired()
            } catch {
                guard messagePanel.model.message?.id == id else { return }
                messagePanel.model.phase = .failed
            }
        }
    }

    private func invalidate(keys: [String], all: Bool) {
        decisions.invalidate(keys: keys, all: all)
        if let t = target, all || keys.contains(t.key) { evaluateTarget() }
        hub.broadcast(.recheck(subjectKeys: all ? nil : keys, all: all))
    }

    // MARK: Unlock

    /// Sends a parent unlock code. Throws `APIError` (404 `code_invalid`, 429) or a transport error.
    func unlock(code: String) async throws {
        guard let api else { throw APIError.transport("not paired") }
        let r = try await api.unlock(UnlockRequest(code: code, sentAt: Date()))
        setUnlock(UnlockState(startedAt: decisions.now, until: r.until))
        Log.info("unlocked for \(r.minutes) min")
    }

    func lockNow() {
        guard unlock != nil else { return }
        enqueue(DeviceEvent(type: .relocked, at: Date(), sessionID: lifecycle.sessionID))
        kickUpload()
        setUnlock(nil)
        Log.info("locked again by the user")
    }

    func requestFullUnlock(id: String) async throws -> AccessRequestCreated {
        guard let api else { throw APIError.transport("not paired") }
        let req = AccessRequestCreate(id: id, checkID: nil, subject: Self.unlockSubject, message: nil)
        let r = try await api.createAccessRequest(req)
        requests[Self.unlockSubject.key] = AccessRequestInfo(
            requestID: r.requestID, subjectKey: Self.unlockSubject.key, phase: phase(r.status))
        return r
    }

    private func setUnlock(_ u: UnlockState?) {
        guard unlock != u else { return }
        unlock = u
        decisions.unlock = u
        if let u { unlockStore.save(u) } else { unlockStore.delete() }
        // The extension asks again: allow while unlocked, the real decisions after.
        hub.broadcast(.recheck(subjectKeys: nil, all: true))
        tick()
        onStateChange?()
    }

    // MARK: Tick

    func tick() {
        guard pairing != nil else { return }
        let now = Date()
        lifecycleTick(now)
        if unlock != nil, !isUnlocked {
            Log.info("unlock ended")
            setUnlock(nil)
            return
        }
        screen = monitor.screen
        let front = screen == .active ? monitor.frontmost : nil
        let bid = front?.bundleIdentifier ?? ""
        let exempt = front == nil || env.isExempt(bid)
        let chromeFront = !exempt && env.isChrome(bid)

        var candidate: Subject?
        var media = false
        let since = monitor.secondsSinceInput
        if let front, !exempt {
            if chromeFront {
                if let tab = hub.focusedTab {
                    candidate = tab.subject
                    media = tab.mediaPlaying
                }
            } else {
                candidate = .app(
                    bundleID: bid, name: front.localizedName ?? bid,
                    windowTitle: monitor.windowTitle(pid: front.processIdentifier), isBrowser: monitor.isBrowser(bid),
                    process: terminalCommand(front, bid, now: now))
                if since >= timing.idleSeconds { media = monitor.holdsDisplayAssertion(pid: front.processIdentifier) }
            }
        }
        let r = OnScreen.evaluate(
            ActivitySample(screen: screen, subject: candidate, secondsSinceInput: since, mediaPlaying: media), now: now,
            idleSeconds: timing.idleSeconds)
        idle = r.idle
        onScreenKey = r.subject?.key

        if isUnlocked {
            // A parent uses the Mac: no overlays, no checks, no usage.
            onScreenKey = nil
            setTarget(nil)
            if extensionOverlayWanted {
                extensionOverlayWanted = false
                refreshOverlay()
            }
            for s in segments.update(subject: nil, now: now, endAt: r.endAt, mediaPlaying: false) {
                enqueue(s)
                kickUpload()
            }
            for seg in background.update(subjects: [], now: now, flushInterval: timing.segmentFlushSeconds) {
                enqueue(seg)
            }
            if !monitor.systemAsleep, now >= nextHeartbeatAt { heartbeat() }
            if !outbox.isEmptyQueue, now >= nextUploadAt { upload() }
            return
        }

        // App enforcement follows the frontmost app, idle or not.
        if let front, !exempt, !chromeFront, let s = candidate {
            if let bid = s.bundleID { uploadAppIconIfNeeded(bid, app: front) }
            setTarget(Target(key: s.key, subject: s, pid: front.processIdentifier, info: targetInfo(front, s)))
        } else {
            setTarget(nil)
        }
        updateExtensionHealth(chromeFront: chromeFront, chrome: chromeFront ? front : nil, now: now)
        recheckExpiredWeb()

        var usage = r.subject
        if let s = usage, s.kind == .web ? decisions.coversPage(s.key) : coversContent(s.key) {
            usage = nil
            onScreenKey = nil
        }
        for s in segments.update(subject: usage, now: now, endAt: r.endAt, mediaPlaying: media) {
            enqueue(s)
            kickUpload()
        }
        if let s = segments.flushIfDue(now: now, interval: timing.segmentFlushSeconds) { enqueue(s) }
        backgroundTick(now, exclude: Set([r.subject?.key, target?.key].compactMap { $0 }))
        if !monitor.systemAsleep, now >= nextHeartbeatAt { heartbeat() }
        if !outbox.isEmptyQueue, now >= nextUploadAt { upload() }
    }

    private var lastAliveWrite = Date.distantPast

    private func lifecycleTick(_ now: Date) {
        if now.timeIntervalSince(lastAliveWrite) >= 30 {
            lastAliveWrite = now
            lifecycle.alive()
        }
    }

    private func targetInfo(_ app: NSRunningApplication, _ s: Subject) -> TargetInfo {
        if let t = target, t.key == s.key { return t.info }
        return TargetInfo(key: s.key, name: s.processName ?? app.localizedName ?? s.key, icon: app.icon)
    }

    // MARK: App icon upload

    private var uploadedIcons: Set<String> = []

    private func uploadRunningAppIcons() {
        for app in NSWorkspace.shared.runningApplications where app.activationPolicy == .regular {
            if let bid = app.bundleIdentifier { uploadAppIconIfNeeded(bid, app: app) }
        }
    }

    private func uploadAppIconIfNeeded(_ bundleID: String, app: NSRunningApplication? = nil) {
        guard let api, !uploadedIcons.contains(bundleID) else { return }
        uploadedIcons.insert(bundleID)
        let image: NSImage?
        if let url = app?.bundleURL ?? NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundleID) {
            image = NSWorkspace.shared.icon(forFile: url.path)
        } else {
            image = app?.icon
        }
        guard let image, let png = Self.renderIconPNG(image, size: 128) else { return }
        Task {
            do {
                try await api.uploadAppIcon(bundleID: bundleID, png: png)
            } catch {
                self.uploadedIcons.remove(bundleID)
            }
        }
    }

    private static func renderIconPNG(_ image: NSImage, size: Int) -> Data? {
        guard
            let rep = NSBitmapImageRep(
                bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8, samplesPerPixel: 4,
                hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)
        else { return nil }
        rep.size = NSSize(width: size, height: size)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        image.draw(
            in: NSRect(x: 0, y: 0, width: size, height: size), from: .zero, operation: .copy, fraction: 1)
        NSGraphicsContext.restoreGraphicsState()
        return rep.representation(using: .png, properties: [:])
    }

    // MARK: Terminal commands

    private var lastScan: (pid: pid_t, at: Date, result: WatchedProcess?)?
    private let processSource = SystemProcessSource()

    /// A watched command in the frontmost terminal app. At most one process scan per second.
    private func terminalCommand(_ app: NSRunningApplication, _ bid: String, now: Date) -> WatchedProcess? {
        // Dev builds scan only test targets: the developer runs these tools all day.
        guard TerminalCommands.isTerminal(bid), env.mayEnforce(bid), let watched = config?.processes,
            !watched.isEmpty
        else { return nil }
        let pid = app.processIdentifier
        if let l = lastScan, l.pid == pid, now.timeIntervalSince(l.at) < 1 { return l.result }
        let r = TerminalCommands.detect(appPID: pid, watched: watched, source: processSource)
        lastScan = (pid, now, r)
        return r
    }

    // MARK: App enforcement

    private func setTarget(_ t: Target?) {
        if t?.key == target?.key {
            if let t { target = t }
            if let t, decisions.fresh(t.key) == nil, checking != t.key { evaluateTarget() }
            return
        }
        if !isUnlocked, let old = target, shown?.effective == .block, env.mayEnforce(old.subject.bundleID ?? "") {
            // A blocked app that loses the front must not stay visible behind other windows.
            NSRunningApplication(processIdentifier: old.pid)?.hide()
        }
        target = t
        shown = nil
        checking = nil
        Log.info("frontmost: \(t?.key ?? "none")")
        refreshOverlay()
        if t != nil { evaluateTarget() }
    }

    /// Applies the cached decision or checks the server.
    private func evaluateTarget() {
        guard let t = target else { return }
        if let d = decisions.fresh(t.key) {
            shown = d
            applyDecisionSideEffects(d, target: t)
            refreshOverlay()
            return
        }
        guard checking != t.key else { return }
        checking = t.key
        Task {
            let d = await decisions.decide(t.subject)
            guard target?.key == t.key else { return }
            checking = nil
            shown = d
            Log.info("decision \(t.key): \(d.value.rawValue) (\(d.source))")
            applyDecisionSideEffects(d, target: t)
            refreshOverlay()
        }
    }

    private func applyDecisionSideEffects(_ d: Decision, target t: Target) {
        if d.effective == .allow || requests[t.key]?.phase == .approved {
            requests[t.key] = nil
        } else if d.effective == .block, let reqID = d.requestID, requests[t.key]?.requestID != reqID {
            requests[t.key] = AccessRequestInfo(requestID: reqID, subjectKey: t.key, phase: .waiting)
        }
    }

    private func coversContent(_ key: String) -> Bool {
        guard let t = target, t.key == key, let d = shown, env.mayEnforce(t.subject.bundleID ?? "") else {
            return false
        }
        return d.effective != .allow
    }

    private func refreshOverlay() {
        if extensionOverlayWanted {
            showOverlay(.extensionMissing(icon: chromeIcon))
            return
        }
        guard let t = target, env.mayEnforce(t.subject.bundleID ?? "") else {
            overlay.hide()
            return
        }
        guard let d = shown else {
            overlay.hide()
            return
        }
        switch d.effective {
        case .allow:
            overlay.hide()
        case .block:
            showOverlay(.block(t.info, reason: d.kidReason, request: requests[t.key]?.phase ?? .idle))
        case .challenge:
            showOverlay(.challenge(t.info, reason: d.kidReason, request: requests[t.key]?.phase ?? .idle))
        }
    }

    private func showOverlay(_ c: OverlayContent) {
        overlay.show(c, on: target.flatMap { monitor.screen(for: $0.pid) })
    }

    private func wireOverlay() {
        let m = overlay.model
        m.onGoBack = { [weak self] in self?.goBack() }
        m.onContinue = { [weak self] in self?.continueChallenge() }
        m.onCompose = { [weak self] in self?.setRequestPhase(.composing) }
        m.onCancel = { [weak self] in self?.setRequestPhase(.idle) }
        m.onAsk = { [weak self] msg in self?.askParent(message: msg) }
        m.onOpenExtensions = { [weak self] in self?.openChromeExtensions(snooze: true) }
    }

    private func goBack() {
        guard let t = target else { return }
        if let d = shown, d.effective == .challenge {
            postChallengeResponse(subject: t.subject, checkID: d.checkID, choice: .goBack)
        }
        requests[t.key].map { if $0.phase == .composing || $0.phase == .failed { requests[t.key] = nil } }
        let app = NSRunningApplication(processIdentifier: t.pid)
        overlay.hide()
        if app?.hide() != true {
            NSWorkspace.shared.open(URL(fileURLWithPath: "/System/Library/CoreServices/Finder.app"))
        }
    }

    private func continueChallenge() {
        guard let t = target, let d = shown, d.effective == .challenge else { return }
        decisions.markContinued(t.key)
        shown?.continued = true
        postChallengeResponse(subject: t.subject, checkID: d.checkID, choice: .continue)
        refreshOverlay()
    }

    private func setRequestPhase(_ p: RequestPhase) {
        guard let t = target else { return }
        var r = requests[t.key] ?? AccessRequestInfo(requestID: "", subjectKey: t.key, phase: .idle)
        r.phase = p
        requests[t.key] = r
        refreshOverlay()
    }

    private func askParent(message: String?) {
        guard let t = target, let api else { return }
        let id = requests[t.key]?.clientID ?? UUID().uuidString.lowercased()
        setRequestPhase(.sending)
        requests[t.key]?.clientID = id
        let req = AccessRequestCreate(id: id, checkID: shown?.checkID, subject: t.subject, message: message)
        Task {
            do {
                let r = try await api.createAccessRequest(req)
                requests[t.key] = AccessRequestInfo(requestID: r.requestID, subjectKey: t.key, phase: phase(r.status))
                overlay.model.message = ""
            } catch {
                requests[t.key] = AccessRequestInfo(requestID: "", subjectKey: t.key, phase: .failed, clientID: id)
            }
            if target?.key == t.key { refreshOverlay() }
        }
    }

    private func phase(_ s: AccessRequestState) -> RequestPhase {
        switch s {
        case .pending: .waiting
        case .approved: .approved
        case .denied: .denied
        case .expired: .expired
        }
    }

    private func resolve(_ status: AccessRequestStatus) {
        hub.broadcast(.requestResolved(status))
        let isUnlock =
            status.grant?.scope.kind == "unlock"
            || requests[Self.unlockSubject.key]?.requestID == status.requestID
        if isUnlock {
            if let existing = requests[Self.unlockSubject.key] {
                var info = existing
                info.phase = phase(status.status)
                requests[Self.unlockSubject.key] = info
            }
            if status.status == .approved, let endsAt = status.grant?.endsAt {
                if endsAt > decisions.now { setUnlock(UnlockState(startedAt: decisions.now, until: endsAt)) }
                requests[Self.unlockSubject.key] = nil
            }
            onUnlockRequestChanged?(status.status)
            return
        }
        let isUnpair =
            status.grant?.scope.kind == "unpair"
            || requests[Self.unpairSubject.key]?.requestID == status.requestID
        if isUnpair {
            if let existing = requests[Self.unpairSubject.key] {
                var info = existing
                info.phase = phase(status.status)
                requests[Self.unpairSubject.key] = info
            }
            onUnpairRequestChanged?(status.status)
            if status.status == .approved {
                handleUnpaired()
            }
            return
        }
        guard let (key, found) = requests.first(where: { $0.value.requestID == status.requestID }) else { return }
        var info = found
        info.phase = phase(status.status)
        requests[key] = info
        if status.status == .approved {
            decisions.invalidate(keys: [key], all: false)
            hub.broadcast(.recheck(subjectKeys: [key], all: false))
            if target?.key == key {
                refreshOverlay()
                evaluateTarget()
            }
        } else if target?.key == key {
            refreshOverlay()
        }
    }

    private func refreshPendingRequests() {
        guard let api else { return }
        for info in requests.values where info.phase == .waiting && !info.requestID.isEmpty {
            Task {
                if let s = try? await api.accessRequest(info.requestID), s.status != .pending { resolve(s) }
            }
        }
    }

    private func postChallengeResponse(subject: Subject, checkID: String?, choice: ChallengeChoice) {
        guard let api else { return }
        let now = Date()
        let req = ChallengeResponseRequest(
            id: UUID().uuidString.lowercased(), checkID: checkID, subject: subject, choice: choice, at: now, sentAt: now
        )
        Task {
            var backoff = Backoff.requests
            for _ in 0..<6 {
                do {
                    var r = req
                    r.sentAt = Date()
                    try await api.challengeResponse(r)
                    return
                } catch let e as APIError where !e.isRetryable {
                    return
                } catch {
                    try? await Task.sleep(for: .seconds(backoff.next()))
                }
            }
        }
    }

    // MARK: Chrome extension health

    private var chromeIcon: NSImage? {
        NSWorkspace.shared.runningApplications.first { env.isChrome($0.bundleIdentifier ?? "") }?.icon
    }

    private var extensionOverlayWanted = false

    var extensionStatus: ExtensionStatus {
        if extensionHealth.isMissing { return .missing }
        return hub.instances.isEmpty ? .unknown : .ok
    }

    private func updateExtensionHealth(chromeFront: Bool, chrome: NSRunningApplication?, now: Date) {
        let watched =
            chromeFront && env.mayEnforce(chrome?.bundleIdentifier ?? "")
            && !monitor.windowFrames(pid: chrome?.processIdentifier ?? 0).isEmpty
        let change = extensionHealth.update(
            chromeWatched: watched, lastFocusedReport: hub.lastFocusedReportAt, now: now,
            threshold: timing.extensionMissingSeconds)
        switch change {
        case .missing(let since):
            Log.info("extension missing since \(ProtocolDate.string(since))")
            enqueue(
                DeviceEvent(
                    type: .extensionMissing, at: now, sessionID: lifecycle.sessionID,
                    data: ["since": .string(ProtocolDate.string(since))]))
        case .ok:
            Log.info("extension back")
            enqueue(
                DeviceEvent(
                    type: .extensionOK, at: now, sessionID: lifecycle.sessionID,
                    data: ["version": .string(hub.newestVersion ?? "")]))
        case nil:
            break
        }
        if change != nil {
            kickUpload()
            onStateChange?()
        }
        let wanted = watched && extensionHealth.isMissing && now >= extensionSnoozedUntil
        if wanted != extensionOverlayWanted {
            extensionOverlayWanted = wanted
            refreshOverlay()
        }
    }

    func openChromeExtensions(snooze: Bool) {
        if snooze {
            extensionSnoozedUntil = Date() + 60
            extensionOverlayWanted = false
            refreshOverlay()
        }
        let url = URL(string: "chrome://extensions")!
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(url.absoluteString, forType: .string)
        openInChrome(url, fallbackToDefaultBrowser: false)
    }

    func openInChrome(_ url: URL, fallbackToDefaultBrowser: Bool = true) {
        // Dev builds never open the developer's Chrome: only Chrome for Testing.
        let ids = env.isDev ? ["com.google.chrome.for.testing"] : ["com.google.Chrome"]
        if let app = ids.lazy.compactMap({ NSWorkspace.shared.urlForApplication(withBundleIdentifier: $0) }).first {
            NSWorkspace.shared.open([url], withApplicationAt: app, configuration: NSWorkspace.OpenConfiguration())
            return
        }
        if fallbackToDefaultBrowser && !env.isDev {
            NSWorkspace.shared.open(url)
        }
    }

    /// Re-check the focused tab and the media tabs when their cache entries expire.
    private func recheckExpiredWeb() {
        var keys = Set(hub.mediaSubjects(onScreenKey: nil).map(\.key))
        if let tab = hub.focusedTab { keys.insert(tab.subject.key) }
        var sent: [String: Date] = [:]
        var due: [String] = []
        for key in keys {
            guard let exp = decisions.expiresAt(key) else { continue }
            sent[key] = recheckSentFor[key]
            if exp <= decisions.now, recheckSentFor[key] != exp {
                sent[key] = exp
                due.append(key)
            }
        }
        recheckSentFor = sent
        if !due.isEmpty { hub.broadcast(.recheck(subjectKeys: due.sorted(), all: false)) }
    }

    // MARK: Background media

    /// Records media that plays off screen (Chrome media tabs, apps that are not frontmost) as
    /// `background` segments. Checks those apps; a blocked one is asked to quit (it cannot be paused).
    private func backgroundTick(_ now: Date, exclude: Set<String>) {
        var subjects: [Subject] = []
        if screen != .asleep {
            subjects = hub.mediaSubjects(onScreenKey: nil).filter {
                !exclude.contains($0.key) && !decisions.coversPage($0.key)
            }
            let pids = monitor.mediaPIDs()
            for app in NSWorkspace.shared.runningApplications
            where app.activationPolicy == .regular && pids.contains(app.processIdentifier) {
                guard let bid = app.bundleIdentifier, !env.isExempt(bid), !env.isChrome(bid) else { continue }
                let s = Subject.app(bundleID: bid, name: app.localizedName ?? bid, isBrowser: monitor.isBrowser(bid))
                if exclude.contains(s.key) || enforceBackground(app, s, now) { continue }
                subjects.append(s)
            }
        }
        for seg in background.update(subjects: subjects, now: now, flushInterval: timing.segmentFlushSeconds) {
            enqueue(seg)
        }
    }

    /// True when the app is blocked: no segment, and the app is asked to quit.
    private func enforceBackground(_ app: NSRunningApplication, _ s: Subject, _ now: Date) -> Bool {
        guard let d = decisions.fresh(s.key) else {
            if !backgroundChecking.contains(s.key), checking != s.key {
                backgroundChecking.insert(s.key)
                Task {
                    _ = await decisions.decide(s)
                    backgroundChecking.remove(s.key)
                }
            }
            return false
        }
        guard d.effective == .block else { return false }
        let pid = app.processIdentifier
        if env.mayEnforce(s.bundleID ?? ""), now.timeIntervalSince(quitAskedAt[pid] ?? .distantPast) >= 30 {
            quitAskedAt = quitAskedAt.filter { now.timeIntervalSince($0.value) < 30 }
            quitAskedAt[pid] = now
            Log.info("blocked app plays media in the background: quit \(s.key)")
            app.hide()
            app.terminate()
        }
        return true
    }

    // MARK: Uploads

    private func enqueue(_ e: DeviceEvent) {
        outbox.add(e)
        saveOutbox()
    }

    private func enqueue(_ s: UsageSegment) {
        outbox.add(s)
        saveOutbox()
    }

    private func saveOutbox() { outboxStore.save(outbox) }

    private func kickUpload() {
        nextUploadAt = .distantPast
        upload()
    }

    var queueLength: Int { outbox.count }

    private func upload() {
        guard !uploading, let api, Date() >= nextUploadAt else { return }
        uploading = true
        Task {
            defer { uploading = false }
            do {
                while true {
                    let ev = outbox.eventBatch()
                    if !ev.isEmpty {
                        _ = try await api.events(EventsRequest(sentAt: Date(), events: ev.map(\.value)))
                        outbox.sent(events: ev)
                        saveOutbox()
                        continue
                    }
                    let seg = outbox.segmentBatch()
                    if seg.isEmpty { break }
                    _ = try await api.usage(UsageRequest(sentAt: Date(), segments: seg.map(\.value)))
                    outbox.sent(segments: seg)
                    saveOutbox()
                    if seg.count < Outbox.batchSize { break }
                }
                uploadBackoff.reset()
                nextUploadAt = Date() + timing.segmentFlushSeconds
            } catch APIError.unpaired {
                handleUnpaired()
            } catch {
                var delay = uploadBackoff.next()
                if case APIError.http(_, _, _, let retry?) = error { delay = max(delay, retry) }
                nextUploadAt = Date() + delay
                Log.info("upload failed, retry in \(Int(delay)) s: \(error)")
            }
        }
    }

    private func heartbeat() {
        guard let api, !heartbeatInFlight else { return }
        heartbeatInFlight = true
        nextHeartbeatAt = Date() + timing.heartbeatSeconds
        let req = HeartbeatRequest(
            sentAt: Date(), sessionID: lifecycle.sessionID,
            state: .init(
                screen: screen, idle: idle, subjectKey: onScreenKey,
                extension: .init(status: extensionStatus, version: hub.newestVersion, instances: hub.instances.count),
                queueLength: outbox.count))
        Task {
            defer { heartbeatInFlight = false }
            do {
                let r = try await api.heartbeat(req)
                lifecycle.alive()
                if r.configVersion != config?.configVersion { await refreshConfig() }
            } catch APIError.unpaired {
                handleUnpaired()
            } catch {
                Log.info("heartbeat: \(error)")
            }
        }
    }

    // MARK: Sleep and wake

    /// Sends `sleep` before the Mac sleeps, so the server does not see a silent device. `done` lets
    /// sleep go on; the caller limits the wait to 2 s.
    private func systemWillSleep(done: @escaping @MainActor () -> Void) {
        guard pairing != nil, let api else { return done() }
        if let s = segments.close(at: Date()) { enqueue(s) }
        for s in background.close(at: Date()) { enqueue(s) }
        enqueue(DeviceEvent(type: .sleep, at: Date(), sessionID: lifecycle.sessionID))
        let batch = outbox.eventBatch()
        Task {
            if (try? await api.events(EventsRequest(sentAt: Date(), events: batch.map(\.value)), timeout: 3)) != nil {
                outbox.sent(events: batch)
                saveOutbox()
            }
            done()
            kickUpload()
        }
    }

    private func systemDidWake() {
        guard pairing != nil else { return }
        nextHeartbeatAt = .distantPast
        enqueue(DeviceEvent(type: .wake, at: Date(), sessionID: lifecycle.sessionID))
        // The network is often not back yet; the upload retries with backoff.
        kickUpload()
        tick()
    }
}

extension Outbox {
    var isEmptyQueue: Bool { count == 0 }
}

// MARK: Extension hub delegate

extension Agent: ExtensionHubDelegate {
    var hubPaired: Bool { pairing != nil }

    func hubCheck(_ subject: Subject, onPending: @escaping @MainActor () -> Void) async -> Decision? {
        guard pairing != nil else { return nil }
        let d = await decisions.decide(subject, onPending: onPending)
        if let id = d.requestID, requests[subject.key]?.requestID != id {
            requests[subject.key] = AccessRequestInfo(requestID: id, subjectKey: subject.key, phase: .waiting)
        }
        return d
    }

    func hubChallengeResponse(subject: Subject, checkID: String?, choice: ChallengeChoice) {
        if choice == .continue { decisions.markContinued(subject.key) }
        postChallengeResponse(subject: subject, checkID: checkID, choice: choice)
    }

    func hubAccessRequest(id: String, subject: Subject, checkID: String?, message: String?) async throws
        -> AccessRequestCreated
    {
        guard let api else { throw APIError.transport("not paired") }
        let r = try await api.createAccessRequest(
            AccessRequestCreate(id: id, checkID: checkID, subject: subject, message: message))
        requests[subject.key] = AccessRequestInfo(
            requestID: r.requestID, subjectKey: subject.key, phase: phase(r.status))
        return r
    }

    func hubStateChanged() {
        tick()
        onStateChange?()
    }
}
