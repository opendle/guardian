import Foundation
import XCTest

@testable import GuardianShared
@testable import PCKit

/// URLProtocol mock server supporting per-route dynamic handlers.
private final class MockHTTPServer: URLProtocol, @unchecked Sendable {
    struct Reply: Sendable {
        var status: Int
        var body: Data
        var headers: [String: String] = ["Content-Type": "application/json"]
    }

    struct RecordedRequest: Sendable {
        var method: String
        var path: String
        var body: Data?
        var authHeader: String?
    }

    typealias Handler = @Sendable (RecordedRequest) -> Reply

    nonisolated(unsafe) static var handlers: [String: Handler] = [:]
    nonisolated(unsafe) static var requests: [RecordedRequest] = []
    static let lock = NSLock()

    static func reset() {
        lock.withLock {
            handlers = [:]
            requests = []
        }
    }

    static func set(_ route: String, status: Int, body: JSONValue?) {
        let data = body.map { try! JSONCoding.encoder.encode($0) } ?? Data()
        lock.withLock {
            handlers[route] = { _ in Reply(status: status, body: data) }
        }
    }

    static func setHandler(_ route: String, _ handler: @escaping Handler) {
        lock.withLock { handlers[route] = handler }
    }

    static func recordedRequests() -> [RecordedRequest] {
        lock.withLock { requests }
    }

    static var session: URLSession {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockHTTPServer.self]
        return URLSession(configuration: config)
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var bodyData = request.httpBody
        if bodyData == nil, let stream = request.httpBodyStream {
            stream.open()
            var data = Data()
            var buf = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let n = stream.read(&buf, maxLength: buf.count)
                if n <= 0 { break }
                data.append(buf, count: n)
            }
            stream.close()
            bodyData = data
        }

        let recorded = RecordedRequest(
            method: request.httpMethod ?? "GET",
            path: request.url?.path ?? "",
            body: bodyData,
            authHeader: request.value(forHTTPHeaderField: "Authorization"))
        let routeKey = "\(recorded.method) \(recorded.path)"

        let reply: Reply = Self.lock.withLock {
            Self.requests.append(recorded)
            if let handler = Self.handlers[routeKey] {
                return handler(recorded)
            }
            return Reply(status: 404, body: Data(#"{"error":{"code":"not_found","message":"no route"}}"#.utf8))
        }

        let response = HTTPURLResponse(
            url: request.url!, statusCode: reply.status, httpVersion: "HTTP/1.1", headerFields: reply.headers)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: reply.body)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}

@MainActor
private final class FakeStreamDriver: StreamDriver {
    var onSignal: ((StreamClient.Signal) -> Void)?
    private(set) var startCount = 0
    private(set) var stopCount = 0
    private(set) var running = false

    func start() {
        startCount += 1
        running = true
    }

    func stop() {
        stopCount += 1
        running = false
    }

    func emit(_ signal: StreamClient.Signal) {
        onSignal?(signal)
    }
}

@MainActor
final class SafariRuntimeTests: XCTestCase {
    private var tempDir: URL!
    private var container: SharedContainer!
    private var fakeStream: FakeStreamDriver!
    private var clockNow: Date!
    private var wallNow: Date!
    private var runtime: SafariRuntime!

    private let youtube = Subject.web(
        url: "https://www.youtube.com/watch?v=abc123",
        title: "Science Video",
        meta: ["site": "youtube", "video_id": "abc123", "channel_id": "UC123", "page": "watch"])
    private let wikipedia = Subject.web(
        url: "https://en.wikipedia.org/wiki/IPad",
        title: "iPad")

    override func setUp() async throws {
        MockHTTPServer.reset()
        tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("guardian-runtime-tests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        container = SharedContainer(directory: tempDir, useFileTokenStorage: true)
        fakeStream = FakeStreamDriver()
        clockNow = Date(timeIntervalSince1970: 1_765_000_000)
        wallNow = Date(timeIntervalSince1970: 1_765_000_000)
        configureDefaultRoutes()
    }

    override func tearDown() async throws {
        runtime?.shutdown()
        runtime = nil
        try? FileManager.default.removeItem(at: tempDir)
    }

    private func configureDefaultRoutes() {
        MockHTTPServer.set(
            "GET /api/device/v1/config",
            status: 200,
            body: [
                "config_version": 10,
                "device": ["id": "dev-1", "name": "Alice iPad"],
                "kid": ["id": "kid-1", "name": "Alice"],
                "timing": [
                    "heartbeat_seconds": 60,
                    "segment_flush_seconds": 15,
                    "idle_seconds": 120,
                    "extension_missing_seconds": 20,
                    "check_timeout_seconds": 12,
                    "pending_ui_delay_ms": 400,
                    "max_ttl_seconds": 900,
                    "stale_cache_max_seconds": 86400,
                ],
                "offline_default_action": "challenge",
                "processes": .array([]),
            ])
        MockHTTPServer.set("POST /api/device/v1/events", status: 200, body: ["accepted": 1])
        MockHTTPServer.set("POST /api/device/v1/usage", status: 200, body: ["accepted": 1])
        MockHTTPServer.set(
            "POST /api/device/v1/heartbeat",
            status: 200,
            body: ["server_time": "2026-12-06T12:00:00.000Z", "config_version": 10])
        MockHTTPServer.set("POST /api/device/v1/challenge-responses", status: 204, body: nil)
    }

    private func savePairing() {
        container.pairingStore.save(
            PairingRecord(
                serverURL: URL(string: "https://guardian.test")!,
                deviceID: "dev-1",
                deviceName: "Alice iPad",
                kidName: "Alice",
                token: "dt_test"))
    }

    private func makeRuntime(idleShutdownSeconds: TimeInterval = 90) -> SafariRuntime {
        let rt = SafariRuntime(
            container: container,
            appVersion: "1.0.1",
            clientVersion: "1.0.1 (1)",
            extensionVersion: "1.0.1.1",
            apiFactory: { record in
                APIClient(
                    serverURL: record.serverURL,
                    token: record.token,
                    userAgent: "ParentalControl/1.0.1 (iPadOS 18.0.0)",
                    session: MockHTTPServer.session)
            },
            streamFactory: { _ in self.fakeStream },
            clock: { self.clockNow },
            now: { self.wallNow },
            idleShutdownSeconds: idleShutdownSeconds,
            observeDarwinNotifications: false)
        runtime = rt
        return rt
    }

    private func waitUntil(
        timeout: TimeInterval = 2, _ condition: @escaping @MainActor () -> Bool
    ) async {
        let deadline = Date() + timeout
        while !condition(), Date() < deadline {
            try? await Task.sleep(for: .milliseconds(20))
        }
    }

    func testUnpairedHelloIsPassiveAndCheckReturnsNotPaired() async throws {
        let rt = makeRuntime()

        let hello = await rt.handleIncoming(
            .ext(
                .hello(
                    id: "h1", token: "", protocolVersion: 1, extensionVersion: "1.0.1.1", instanceID: "inst-1",
                    chromeVersion: "Safari 18")))
        XCTAssertEqual(
            hello.reply,
            .helloAck(
                replyTo: "h1", appVersion: "1.0.1", extensionVersion: "1.0.1.1", paired: false, pendingUIDelayMs: 400))
        XCTAssertTrue(hello.events.isEmpty)
        XCTAssertEqual(fakeStream.startCount, 0)
        XCTAssertNotNil(container.safariStatusStore.load())

        let check = await rt.handleIncoming(.ext(.check(id: "c1", tabID: 1, subject: youtube)))
        XCTAssertEqual(
            check.reply,
            .error(replyTo: "c1", code: "not_paired", message: "Guardian is not paired."))

        let challenge = await rt.handleIncoming(
            .ext(.challengeResponse(id: "cr1", tabID: 1, checkID: nil, subject: youtube, choice: .continue)))
        XCTAssertEqual(
            challenge.reply,
            .error(replyTo: "cr1", code: "not_paired", message: "Guardian is not paired."))

        let access = await rt.handleIncoming(
            .ext(.accessRequest(id: "ar1", tabID: 1, requestID: "req-1", checkID: nil, subject: youtube, message: nil)))
        XCTAssertEqual(
            access.reply,
            .error(replyTo: "ar1", code: "not_paired", message: "Guardian is not paired."))
    }

    func testPairedHelloStartsStreamConfigAndStartedEventOnce() async throws {
        savePairing()
        let rt = makeRuntime()

        let reply1 = await rt.handleIncoming(
            .ext(
                .hello(
                    id: "h1", token: "", protocolVersion: 1, extensionVersion: "1.0.1.1", instanceID: "inst-1",
                    chromeVersion: "Safari")))
        XCTAssertEqual(
            reply1.reply,
            .helloAck(
                replyTo: "h1", appVersion: "1.0.1", extensionVersion: "1.0.1.1", paired: true, pendingUIDelayMs: 400))
        XCTAssertEqual(fakeStream.startCount, 1)

        await waitUntil {
            MockHTTPServer.recordedRequests().contains { $0.path == "/api/device/v1/config" }
                && MockHTTPServer.recordedRequests().contains { $0.path == "/api/device/v1/events" }
        }
        let eventReqs = MockHTTPServer.recordedRequests().filter { $0.path == "/api/device/v1/events" }
        XCTAssertEqual(eventReqs.count, 1)
        let decoded = try JSONCoding.decoder.decode(EventsRequest.self, from: XCTUnwrap(eventReqs[0].body))
        XCTAssertEqual(decoded.events.map(\.type), [.started])

        // Second hello in same process does not send a second `started` event.
        _ = await rt.handleIncoming(
            .ext(
                .hello(
                    id: "h2", token: "", protocolVersion: 1, extensionVersion: "1.0.1.1", instanceID: "inst-1",
                    chromeVersion: "Safari")))
        try? await Task.sleep(for: .milliseconds(50))
        XCTAssertEqual(MockHTTPServer.recordedRequests().filter { $0.path == "/api/device/v1/events" }.count, 1)
    }

    func testCheckCacheHitAndLlmPendingInvalidationWakesPoll() async throws {
        savePairing()
        let rt = makeRuntime()

        MockHTTPServer.set(
            "POST /api/device/v1/check",
            status: 200,
            body: [
                "check_id": "chk-1",
                "subject_key": .string(youtube.key),
                "decision": "allow",
                "source": "default",
                "reason": nil,
                "ttl_seconds": 60,
                "llm_pending": true,
            ])

        let first = await rt.handleIncoming(.ext(.check(id: "c1", tabID: 7, subject: youtube)))
        XCTAssertEqual(
            first.reply,
            .decision(
                replyTo: "c1", tabID: 7, subjectKey: youtube.key, decision: .allow, reason: nil, source: "default",
                checkID: "chk-1"))

        // Cache hit: no second POST /check.
        let second = await rt.handleIncoming(.ext(.check(id: "c2", tabID: 7, subject: youtube)))
        XCTAssertEqual(second.reply?.json["decision"], "allow")
        XCTAssertEqual(MockHTTPServer.recordedRequests().filter { $0.path == "/api/device/v1/check" }.count, 1)

        // Start a long-poll, then emit SSE invalidate_cache -> poll wakes immediately.
        let pollTask = Task { await rt.handleIncoming(.poll(timeoutMs: 10_000)) }
        try? await Task.sleep(for: .milliseconds(30))

        fakeStream.emit(.event(.invalidateCache(keys: [youtube.key], all: false)))
        let pollReply = await pollTask.value
        XCTAssertNil(pollReply.reply)
        XCTAssertEqual(pollReply.events, [.recheck(subjectKeys: [youtube.key], all: false)])

        // Now server returns block after LLM finished.
        MockHTTPServer.set(
            "POST /api/device/v1/check",
            status: 200,
            body: [
                "check_id": "chk-2",
                "subject_key": .string(youtube.key),
                "decision": "block",
                "source": "llm",
                "reason": "Blocked by family rule.",
                "ttl_seconds": 300,
                "llm_pending": false,
            ])
        let third = await rt.handleIncoming(.ext(.check(id: "c3", tabID: 7, subject: youtube)))
        XCTAssertEqual(
            third.reply,
            .decision(
                replyTo: "c3", tabID: 7, subjectKey: youtube.key, decision: .block, reason: "Blocked by family rule.",
                source: "llm", checkID: "chk-2"))
        XCTAssertEqual(MockHTTPServer.recordedRequests().filter { $0.path == "/api/device/v1/check" }.count, 2)
    }

    func testAccessRequestAndResolvedEventWakesPollAndInvalidatesCache() async throws {
        savePairing()
        let rt = makeRuntime()

        MockHTTPServer.set(
            "POST /api/device/v1/check",
            status: 200,
            body: [
                "check_id": "chk-block",
                "subject_key": .string(youtube.key),
                "decision": "block",
                "source": "rule",
                "reason": "Blocked",
                "ttl_seconds": 300,
                "llm_pending": false,
            ])
        _ = await rt.handleIncoming(.ext(.check(id: "c1", tabID: 3, subject: youtube)))
        XCTAssertNotNil(rt.decisions.fresh(youtube.key))

        MockHTTPServer.set(
            "POST /api/device/v1/access-requests",
            status: 201,
            body: [
                "request_id": "req-99",
                "status": "pending",
                "expires_at": "2026-12-06T13:00:00.000Z",
            ])
        let ack = await rt.handleIncoming(
            .ext(
                .accessRequest(
                    id: "ar1", tabID: 3, requestID: "client-uuid-1", checkID: "chk-block", subject: youtube,
                    message: "For homework")))
        XCTAssertEqual(
            ack.reply,
            .accessRequestAck(
                replyTo: "ar1", requestID: "req-99", status: .pending,
                expiresAt: ProtocolDate.parse("2026-12-06T13:00:00.000Z")!))

        let pollTask = Task { await rt.handleIncoming(.poll(timeoutMs: 10_000)) }
        try? await Task.sleep(for: .milliseconds(30))

        let resolved = AccessRequestStatus(
            requestID: "req-99",
            status: .approved,
            grant: Grant(
                endsAt: ProtocolDate.parse("2026-12-06T12:30:00.000Z")!,
                scope: GrantScope(kind: "subject", value: youtube.key, label: "Science Video")))
        fakeStream.emit(.event(.requestResolved(resolved)))

        let pollReply = await pollTask.value
        XCTAssertEqual(pollReply.events, [.requestResolved(resolved)])
        XCTAssertNil(rt.decisions.fresh(youtube.key))
    }

    func testChallengeResponseMarksContinuedAndPostsToServer() async throws {
        savePairing()
        let rt = makeRuntime()

        MockHTTPServer.set(
            "POST /api/device/v1/check",
            status: 200,
            body: [
                "check_id": "chk-chal",
                "subject_key": .string(wikipedia.key),
                "decision": "challenge",
                "source": "rule",
                "reason": "Pause and think.",
                "ttl_seconds": 300,
                "llm_pending": false,
            ])

        let first = await rt.handleIncoming(.ext(.check(id: "c1", tabID: 5, subject: wikipedia)))
        XCTAssertEqual(first.reply?.json["decision"], "challenge")

        let resp = await rt.handleIncoming(
            .ext(.challengeResponse(id: "cr1", tabID: 5, checkID: "chk-chal", subject: wikipedia, choice: .continue)))
        XCTAssertEqual(resp.reply, .ack(replyTo: "cr1"))

        await waitUntil {
            MockHTTPServer.recordedRequests().contains { $0.path == "/api/device/v1/challenge-responses" }
        }
        let posted = MockHTTPServer.recordedRequests().filter { $0.path == "/api/device/v1/challenge-responses" }
        XCTAssertEqual(posted.count, 1)

        // Subsequent check returns cached allow because challenge was continued.
        let afterContinue = await rt.handleIncoming(.ext(.check(id: "c2", tabID: 5, subject: wikipedia)))
        XCTAssertEqual(afterContinue.reply?.json["decision"], "allow")
        XCTAssertEqual(MockHTTPServer.recordedRequests().filter { $0.path == "/api/device/v1/check" }.count, 1)
    }

    func testCoveredPageKeepsItsCheckButDoesNotCountAsUsage() async throws {
        savePairing()
        let rt = makeRuntime()
        MockHTTPServer.set(
            "POST /api/device/v1/check", status: 200,
            body: [
                "check_id": "c1", "subject_key": .string(wikipedia.key), "decision": "challenge", "source": "llm",
                "ttl_seconds": 3600, "reason": "The article includes upsetting images.",
            ])
        _ = await rt.handleIncoming(.ext(.check(id: "c1", tabID: 1, subject: wikipedia)))
        let tab = ExtTab(tabID: 1, windowID: 1, subject: wikipedia, mediaPlaying: false)
        _ = await rt.handleIncoming(.ext(.state(windowFocused: true, tab: tab, mediaTabs: [])))
        XCTAssertTrue(rt.decisions.coversPage(wikipedia.key))
        XCTAssertFalse(MockHTTPServer.recordedRequests().contains { $0.path == "/api/device/v1/usage" })

        wallNow += 90
        clockNow += 90
        _ = await rt.handleIncoming(
            .ext(.challengeResponse(id: "cr1", tabID: 1, checkID: "c1", subject: wikipedia, choice: .continue)))
        XCTAssertFalse(rt.decisions.coversPage(wikipedia.key))
        await waitUntil { MockHTTPServer.recordedRequests().contains { $0.path == "/api/device/v1/usage" } }
        let upload = try XCTUnwrap(MockHTTPServer.recordedRequests().first { $0.path == "/api/device/v1/usage" })
        let usage = try JSONCoding.decoder.decode(UsageRequest.self, from: XCTUnwrap(upload.body))
        XCTAssertEqual(usage.segments.first?.startedAt, wallNow)
    }

    func testStateBuildsActiveAndBackgroundSegmentsAndUploadsUsage() async throws {
        savePairing()
        let rt = makeRuntime()

        let activeTab = ExtTab(tabID: 1, windowID: 1, subject: wikipedia, mediaPlaying: false)
        let bgTab = ExtTab(tabID: 2, windowID: 1, subject: youtube, mediaPlaying: true)
        let stateReply = await rt.handleIncoming(.ext(.state(windowFocused: true, tab: activeTab, mediaTabs: [bgTab])))
        XCTAssertNil(stateReply.reply)

        await waitUntil {
            MockHTTPServer.recordedRequests().contains { $0.path == "/api/device/v1/usage" }
        }

        let usageReqs = MockHTTPServer.recordedRequests().filter { $0.path == "/api/device/v1/usage" }
        XCTAssertFalse(usageReqs.isEmpty)
        let uploadedSegments = try usageReqs.flatMap { req in
            try JSONCoding.decoder.decode(UsageRequest.self, from: XCTUnwrap(req.body)).segments
        }
        XCTAssertTrue(uploadedSegments.contains { $0.subject.key == wikipedia.key && !$0.background && $0.open })
        XCTAssertTrue(uploadedSegments.contains { $0.subject.key == youtube.key && $0.background && $0.open })

        let safariStatus = try XCTUnwrap(container.safariStatusStore.load())
        XCTAssertTrue(safariStatus.windowFocused)
        XCTAssertEqual(safariStatus.activeSubjectKey, wikipedia.key)
    }

    func testUnlockBypassesCheckAndSendsRecheckOnChangeAndExpiry() async throws {
        savePairing()
        let rt = makeRuntime()

        let unlock = UnlockState(startedAt: clockNow, minutes: 10)
        container.unlockStore.save(unlock)
        rt.reloadFromSharedContainer(pushRecheckOnChange: true)

        let pollAfterUnlock = await rt.handleIncoming(.poll(timeoutMs: 200))
        XCTAssertEqual(pollAfterUnlock.events, [.recheck(subjectKeys: nil, all: true)])

        let checkDuringUnlock = await rt.handleIncoming(.ext(.check(id: "c1", tabID: 1, subject: youtube)))
        XCTAssertEqual(
            checkDuringUnlock.reply,
            .decision(
                replyTo: "c1", tabID: 1, subjectKey: youtube.key, decision: .allow, reason: nil, source: "unlock",
                checkID: nil))
        XCTAssertEqual(MockHTTPServer.recordedRequests().filter { $0.path == "/api/device/v1/check" }.count, 0)

        // Advance monotonic clock past unlock expiry and send heartbeat -> recheck event pushed.
        clockNow = clockNow.addingTimeInterval(11 * 60)
        let hbReply = await rt.handleIncoming(.ext(.heartbeat(windowFocused: true)))
        XCTAssertEqual(hbReply.events, [.recheck(subjectKeys: nil, all: true)])
        XCTAssertFalse(rt.isUnlocked)
        XCTAssertNil(container.unlockStore.load())
    }

    func testRemoteUnlockAndFocusChangeRecheckAllTabs() async throws {
        savePairing()
        let rt = makeRuntime()
        _ = await rt.handleIncoming(.ext(.heartbeat(windowFocused: true)))
        await waitUntil { rt.config != nil }

        var cfg = try XCTUnwrap(rt.config)
        cfg.configVersion += 1
        let end = clockNow + 119
        var control = DeviceConfig(
            configVersion: cfg.configVersion, device: cfg.device, kid: cfg.kid, timing: cfg.timing,
            offlineDefaultAction: .challenge, unlockedUntil: end)
        MockHTTPServer.set("GET /api/device/v1/config", status: 200, body: try JSONValue(encoding: control))
        fakeStream.emit(.event(.configChanged(configVersion: control.configVersion)))
        let resumed = await rt.handleIncoming(.poll(timeoutMs: 2000))
        XCTAssertEqual(resumed.events, [.recheck(subjectKeys: nil, all: true)])
        XCTAssertEqual(container.unlockStore.load()?.until, end)
        let allowed = await rt.handleIncoming(.ext(.check(id: "c1", tabID: 1, subject: youtube)))
        XCTAssertEqual(allowed.reply?.json["source"], "unlock")
        XCTAssertFalse(MockHTTPServer.recordedRequests().contains { $0.path == "/api/device/v1/check" })

        control.configVersion += 1
        control.unlockedUntil = nil
        MockHTTPServer.set("GET /api/device/v1/config", status: 200, body: try JSONValue(encoding: control))
        fakeStream.emit(.event(.configChanged(configVersion: control.configVersion)))
        let restricted = await rt.handleIncoming(.poll(timeoutMs: 2000))
        XCTAssertEqual(restricted.events, [.recheck(subjectKeys: nil, all: true)])
        XCTAssertFalse(rt.isUnlocked)
        XCTAssertNil(container.unlockStore.load())

        MockHTTPServer.set(
            "POST /api/device/v1/check", status: 200,
            body: [
                "check_id": "c2", "subject_key": .string(youtube.key), "decision": "block", "source": "rule",
                "ttl_seconds": 300, "reason": "Only Education is available.",
            ])
        let blocked = await rt.handleIncoming(.ext(.check(id: "c2", tabID: 1, subject: youtube)))
        XCTAssertEqual(blocked.reply?.json["decision"], "block")
        XCTAssertEqual(blocked.reply?.json["reason"], "Only Education is available.")
    }

    func testRevokedDevice401ClearsPairing() async throws {
        savePairing()
        let rt = makeRuntime()

        MockHTTPServer.set(
            "POST /api/device/v1/check",
            status: 401,
            body: ["error": ["code": "device_revoked", "message": "Device was unpaired."]])

        let reply = await rt.handleIncoming(.ext(.check(id: "c1", tabID: 1, subject: youtube)))
        XCTAssertEqual(
            reply.reply,
            .error(replyTo: "c1", code: "not_paired", message: "Guardian is not paired."))
        XCTAssertFalse(rt.isPaired)
        XCTAssertNil(container.pairingStore.load())
        XCTAssertEqual(fakeStream.stopCount, 1)
    }

    func testIdleShutdownStopsStream() async throws {
        savePairing()
        let rt = makeRuntime(idleShutdownSeconds: 0.15)

        _ = await rt.handleIncoming(
            .ext(
                .hello(
                    id: "h1", token: "", protocolVersion: 1, extensionVersion: "1.0.1.1", instanceID: "inst-1",
                    chromeVersion: "Safari")))
        XCTAssertTrue(rt.isStreamRunning)

        await waitUntil(timeout: 1.5) { !rt.isStreamRunning }
        XCTAssertFalse(rt.isStreamRunning)
        XCTAssertEqual(fakeStream.stopCount, 1)
    }

    func testSlowCheckPushesPendingEventToPollWaiter() async throws {
        savePairing()
        MockHTTPServer.set(
            "GET /api/device/v1/config",
            status: 200,
            body: [
                "config_version": 11,
                "device": ["id": "dev-1", "name": "Alice iPad"],
                "kid": ["id": "kid-1", "name": "Alice"],
                "timing": ["pending_ui_delay_ms": 40],
                "offline_default_action": "challenge",
                "processes": .array([]),
            ])
        MockHTTPServer.setHandler("POST /api/device/v1/check") { [youtube] _ in
            Thread.sleep(forTimeInterval: 0.2)
            let body: JSONValue = [
                "check_id": "chk-slow",
                "subject_key": .string(youtube.key),
                "decision": "allow",
                "source": "llm",
                "reason": "Educational video.",
                "ttl_seconds": 300,
                "llm_pending": false,
            ]
            return MockHTTPServer.Reply(status: 200, body: try! JSONCoding.encoder.encode(body))
        }

        let rt = makeRuntime()
        rt.decisions.timing.pendingUIDelayMs = 40

        let pollTask = Task { await rt.handleIncoming(.poll(timeoutMs: 5000)) }
        try? await Task.sleep(for: .milliseconds(20))

        let checkTask = Task { await rt.handleIncoming(.ext(.check(id: "c-slow", tabID: 9, subject: youtube))) }

        let pollReply = await pollTask.value
        XCTAssertEqual(
            pollReply.events,
            [
                .decision(
                    replyTo: nil, tabID: 9, subjectKey: youtube.key, decision: .pending, reason: nil, source: nil,
                    checkID: nil)
            ])

        let checkReply = await checkTask.value
        XCTAssertEqual(
            checkReply.reply,
            .decision(
                replyTo: "c-slow", tabID: 9, subjectKey: youtube.key, decision: .allow, reason: nil,
                source: "llm", checkID: "chk-slow"))
    }

    func testTTLExpiryPushesRecheckEvent() async throws {
        savePairing()
        let rt = makeRuntime()

        MockHTTPServer.set(
            "POST /api/device/v1/check",
            status: 200,
            body: [
                "check_id": "chk-short",
                "subject_key": .string(wikipedia.key),
                "decision": "allow",
                "source": "rule",
                "reason": nil,
                "ttl_seconds": 5,
                "llm_pending": false,
            ])

        let tab = ExtTab(tabID: 4, windowID: 1, subject: wikipedia, mediaPlaying: false)
        _ = await rt.handleIncoming(.ext(.state(windowFocused: true, tab: tab, mediaTabs: [])))
        _ = await rt.handleIncoming(.ext(.check(id: "c-short", tabID: 4, subject: wikipedia)))

        clockNow = clockNow.addingTimeInterval(6)
        let pollReply = await rt.handleIncoming(.poll(timeoutMs: 200))
        XCTAssertEqual(pollReply.events, [.recheck(subjectKeys: [wikipedia.key], all: false)])
    }

    func testRawDictionaryBridgeMatchesSafariWireFormat() async throws {
        savePairing()
        let rt = makeRuntime()

        let helloDict = await rt.handleNativeMessage([
            "type": "hello",
            "id": "m1",
            "token": "",
            "protocol": 1,
            "extension_version": "1.0.1.1",
            "instance_id": "safari-1",
        ])
        let reply = try XCTUnwrap(helloDict["reply"] as? [String: Any])
        XCTAssertEqual(reply["type"] as? String, "hello_ack")
        XCTAssertEqual(reply["reply_to"] as? String, "m1")
        XCTAssertEqual(reply["paired"] as? Bool, true)
        XCTAssertNotNil(helloDict["events"] as? [Any])

        let pollDict = await rt.handleNativeMessage(["type": "poll", "timeout_ms": 100])
        XCTAssertNil(pollDict["reply"])
        XCTAssertEqual((pollDict["events"] as? [Any])?.count, 0)
    }
}
