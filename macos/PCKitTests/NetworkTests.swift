import XCTest

@testable import PCKit

/// URLProtocol mock server: routes by "METHOD path".
final class MockServer: URLProtocol, @unchecked Sendable {
    struct Reply: Sendable {
        var status: Int
        var body: Data
        var headers: [String: String] = ["Content-Type": "application/json"]
    }

    nonisolated(unsafe) static var routes: [String: Reply] = [:]
    nonisolated(unsafe) static var requests: [URLRequest] = []
    static let lock = NSLock()

    static func reset() {
        lock.withLock {
            routes = [:]
            requests = []
        }
    }

    static func set(_ route: String, _ status: Int, _ body: JSONValue?) {
        lock.withLock {
            routes[route] = Reply(status: status, body: body.map { try! JSONCoding.encoder.encode($0) } ?? Data())
        }
    }

    static var session: URLSession {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [MockServer.self]
        return URLSession(configuration: c)
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var req = request
        if req.httpBody == nil, let s = req.httpBodyStream {
            s.open()
            var d = Data()
            var buf = [UInt8](repeating: 0, count: 4096)
            while s.hasBytesAvailable {
                let n = s.read(&buf, maxLength: buf.count)
                if n <= 0 { break }
                d.append(buf, count: n)
            }
            s.close()
            req.httpBody = d
        }
        let key = "\(req.httpMethod ?? "GET") \(req.url!.path)"
        let reply =
            Self.lock.withLock {
                Self.requests.append(req)
                return Self.routes[key]
            } ?? Reply(status: 404, body: Data(#"{"error":{"code":"not_found","message":"x"}}"#.utf8))
        let resp = HTTPURLResponse(
            url: req.url!, statusCode: reply.status, httpVersion: "HTTP/1.1", headerFields: reply.headers)!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: reply.body)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}

final class APIClientTests: XCTestCase {
    override func setUp() { MockServer.reset() }

    func client(token: String? = "tok") -> APIClient {
        APIClient(
            serverURL: URL(string: "https://pc.test")!, token: token, userAgent: "ParentalControl/1.0.0 (macOS 27.2.0)",
            session: MockServer.session)
    }

    func testPairAgainstContract() async throws {
        let c = try contract("device/v1/pair.json")
        MockServer.set("POST /api/device/v1/pair", 200, c["response"]?["body"])
        let r = try await client(token: nil).pair(try XCTUnwrap(c["request"]).decode(PairRequest.self))
        XCTAssertEqual(r.deviceToken, "dt_3vQb9xY2kL8mN4pR7sT1uW6zA0cE5fH2")
        let sent = try XCTUnwrap(MockServer.requests.first)
        XCTAssertNil(sent.value(forHTTPHeaderField: "Authorization"))
        XCTAssertEqual(sent.value(forHTTPHeaderField: "User-Agent"), "ParentalControl/1.0.0 (macOS 27.2.0)")
        XCTAssertEqual(try JSONDecoder().decode(JSONValue.self, from: XCTUnwrap(sent.httpBody)), c["request"])
    }

    func testInvalidCode() async throws {
        let c = try contract("device/v1/pair-invalid.json")
        MockServer.set("POST /api/device/v1/pair", 404, c["response"]?["body"])
        do {
            _ = try await client(token: nil).pair(try XCTUnwrap(c["request"]).decode(PairRequest.self))
            XCTFail("no error")
        } catch let APIError.http(status, code, _, _) {
            XCTAssertEqual(status, 404)
            XCTAssertEqual(code, "code_invalid")
        }
    }

    func testRevokedIsUnpaired() async throws {
        let c = try contract("device/v1/error-revoked.json")
        MockServer.set("POST /api/device/v1/heartbeat", 401, c["response"]?["body"])
        let req = try contract("device/v1/heartbeat.json")["request"]!.decode(HeartbeatRequest.self)
        do {
            _ = try await client().heartbeat(req)
            XCTFail("no error")
        } catch {
            XCTAssertEqual(error as? APIError, .unpaired(code: "device_revoked"))
        }
        XCTAssertEqual(MockServer.requests.first?.value(forHTTPHeaderField: "Authorization"), "Bearer tok")
    }

    func testCheckAndConfig() async throws {
        let check = try contract("device/v1/check-app.json")
        MockServer.set("POST /api/device/v1/check", 200, check["response"]?["body"])
        MockServer.set("GET /api/device/v1/config", 200, try contract("device/v1/config.json")["response"]?["body"])
        let r = try await client().check(try check["request"]!.decode(CheckRequest.self), timeout: 5)
        XCTAssertEqual(r.decision, .challenge)
        let cfg = try await client().config()
        XCTAssertEqual(cfg.configVersion, 42)
    }

    func testChallengeResponse204() async throws {
        MockServer.set("POST /api/device/v1/challenge-responses", 204, nil)
        let req = try contract("device/v1/challenge-response.json")["request"]!.decode(ChallengeResponseRequest.self)
        try await client().challengeResponse(req)
    }

    func testRespondToMessage() async throws {
        let c = try contract("device/v1/message-respond.json")
        MockServer.set(
            "POST /api/device/v1/messages/0193a6c7-0000-7000-8000-000000000010/respond", 200, c["response"]?["body"])
        let req = try XCTUnwrap(c["request"]).decode(MessageRespondRequest.self)
        let res = try await client().respondToMessage("0193a6c7-0000-7000-8000-000000000010", req)
        XCTAssertEqual(res.status, .replied)
        let sent = try XCTUnwrap(MockServer.requests.first)
        XCTAssertEqual(try JSONDecoder().decode(JSONValue.self, from: XCTUnwrap(sent.httpBody)), c["request"])
    }
}

/// Stub check API for DecisionService tests.
final class StubAPI: DeviceAPI, @unchecked Sendable {
    let lock = NSLock()
    var calls = 0
    var delay: TimeInterval = 0
    var result: Result<CheckResponse, APIError>

    init(_ result: Result<CheckResponse, APIError>) { self.result = result }

    func check(_ req: CheckRequest, timeout: TimeInterval) async throws -> CheckResponse {
        lock.withLock { calls += 1 }
        if delay > 0 { try await Task.sleep(for: .seconds(delay)) }
        var r = try lock.withLock { result }.get()
        r.subjectKey = req.subject.key
        return r
    }
}

@MainActor
final class DecisionServiceTests: XCTestCase {
    let subject = Subject.app(bundleID: "com.a", name: "A")

    func service(_ api: StubAPI) -> DecisionService {
        let s = DecisionService(store: nil)
        s.api = api
        return s
    }

    func testCacheHitMakesNoRequest() async {
        let api = StubAPI(.success(response("x", .block)))
        let s = service(api)
        let d1 = await s.decide(subject)
        let d2 = await s.decide(subject)
        XCTAssertEqual(d1.value, .block)
        XCTAssertEqual(d2, d1)
        XCTAssertEqual(api.calls, 1)
    }

    func testConcurrentChecksShareOneRequest() async {
        let api = StubAPI(.success(response("x", .allow)))
        api.delay = 0.2
        let s = service(api)
        let subject = self.subject
        let a = Task { await s.decide(subject) }
        let b = Task { await s.decide(subject) }
        let (da, db) = await (a.value, b.value)
        XCTAssertEqual(da.value, .allow)
        XCTAssertEqual(db.value, .allow)
        XCTAssertEqual(api.calls, 1)
    }

    func testPendingCallbackAfterDelay() async {
        let api = StubAPI(.success(response("x", .allow)))
        api.delay = 0.3
        let s = service(api)
        s.timing.pendingUIDelayMs = 50
        var pending = false
        _ = await s.decide(subject) { pending = true }
        XCTAssertTrue(pending)

        let fast = service(StubAPI(.success(response("x", .allow))))
        fast.timing.pendingUIDelayMs = 200
        var pending2 = false
        _ = await fast.decide(subject) { pending2 = true }
        try? await Task.sleep(for: .milliseconds(300))
        XCTAssertFalse(pending2)
    }

    func testTimeoutFallsBackToOfflineDefault() async {
        let api = StubAPI(.success(response("x", .allow)))
        api.delay = 2
        let s = service(api)
        s.timing.checkTimeoutSeconds = 0.1
        s.offlineDefault = .block
        let d = await s.decide(subject)
        XCTAssertEqual(d.value, .block)
        XCTAssertEqual(d.source, "default")
        XCTAssertNil(d.checkID)
    }

    func testNetworkErrorUsesStale() async {
        let api = StubAPI(.success(response("x", .allow, ttl: 5)))
        let s = service(api)
        _ = await s.decide(subject)
        s.invalidate(keys: [subject.key], all: false)
        api.result = .failure(.transport("offline"))
        let d = await s.decide(subject)
        XCTAssertEqual(d.value, .allow)
        XCTAssertEqual(d.source, "default")
    }

    func testUnpairedCallback() async {
        let s = service(StubAPI(.failure(.unpaired(code: "device_revoked"))))
        var unpaired = false
        s.onUnpaired = { unpaired = true }
        _ = await s.decide(subject)
        XCTAssertTrue(unpaired)
    }

    func testExpiryUsesMonotonicClock() async {
        let b = ClockTests.Box()
        let clock = MonotonicClock(wall: { b.wall }, mono: { b.mono })
        let s = DecisionService(store: nil, clock: clock.now)
        let api = StubAPI(.success(response("x", .block, ttl: 60)))
        s.api = api
        _ = await s.decide(subject)
        b.wall = t0 - 86400
        b.mono += 61
        XCTAssertNil(s.fresh(subject.key))
    }

    func testInvalidateDuringCheckRechecks() async {
        let api = StubAPI(.success(response("x", .allow)))
        api.delay = 0.2
        let s = service(api)
        let subject = self.subject
        let t = Task { await s.decide(subject) }
        try? await Task.sleep(for: .milliseconds(50))
        api.lock.withLock { api.result = .success(response("x", .block)) }
        s.invalidate(keys: [], all: true)
        let d = await t.value
        XCTAssertEqual(d.value, .block)
        XCTAssertEqual(s.fresh(subject.key)?.value, .block)
        XCTAssertEqual(api.calls, 2)
    }

    func testUnlockCancelsPendingCheckAndEndsAtExactTime() async throws {
        let api = StubAPI(.success(response("x", .block)))
        api.delay = 0.3
        var now = t0
        let s = DecisionService(store: nil, clock: { now })
        s.api = api
        let subject = self.subject
        let t = Task { await s.decide(subject) }
        while api.lock.withLock({ api.calls }) == 0 { await Task.yield() }
        s.unlock = UnlockState(startedAt: now, until: now + 71)
        let result = await t.value
        XCTAssertEqual(result.effective, .allow)
        XCTAssertEqual(result.source, "unlock")
        XCTAssertTrue(s.cache.entries.isEmpty)
        now += 71
        XCTAssertNil(s.fresh(subject.key))
        s.unlock = nil
        let checked = await s.decide(subject)
        XCTAssertEqual(checked.effective, .block)
        XCTAssertEqual(api.calls, 2)
    }

    func testConfiguredCacheSurvivesRestart() async throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("cache-\(UUID()).json")
        defer { try? FileManager.default.removeItem(at: url) }
        var timing = Timing()
        timing.maxTTLSeconds = 7200
        let service = DecisionService(store: JSONFileStore(url: url), timing: timing, clock: { t0 })
        service.api = StubAPI(.success(response("x", .challenge, ttl: 8000)))
        _ = await service.decide(subject)
        service.markContinued(subject.key)
        var now = t0 + 1
        let restarted = DecisionService(store: JSONFileStore(url: url), timing: timing, clock: { now })
        now = t0 + 7199
        XCTAssertEqual(restarted.fresh(subject.key)?.effective, .allow)
        now = t0 + 7200
        XCTAssertNil(restarted.fresh(subject.key))
    }

    func testPersistence() async throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("cache-\(UUID()).json")
        defer { try? FileManager.default.removeItem(at: url) }
        let s = DecisionService(store: JSONFileStore(url: url))
        s.api = StubAPI(.success(response("x", .block)))
        _ = await s.decide(subject)
        let s2 = DecisionService(store: JSONFileStore(url: url))
        XCTAssertEqual(s2.fresh(subject.key)?.value, .block)
    }
}

final class StreamParsingTests: XCTestCase {
    func testStreamEventsOverSSE() throws {
        var p = SSEParser()
        let text = """
            : ping

            event: invalidate_cache
            data: {"all": true}

            event: request_resolved
            data: {"request_id": "r1", "status": "denied"}

            event: future_event
            data: {}


            """
        let events = try p.feed(Array(text.utf8)).map { try StreamEvent(event: $0.event, data: Data($0.data.utf8)) }
        XCTAssertEqual(events.count, 3)
        XCTAssertEqual(events[0], .invalidateCache(keys: [], all: true))
        XCTAssertEqual(events[1], .requestResolved(.init(requestID: "r1", status: .denied, grant: nil)))
        XCTAssertEqual(events[2], .unknown("future_event"))
    }
}
