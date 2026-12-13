import XCTest

@testable import PCKit

@MainActor
final class FakeHubDelegate: ExtensionHubDelegate {
    var hubPaired = true
    var decision = Decision(subjectKey: "", value: .allow, source: "rule", reason: "ok", checkID: "c1")
    var checkDelay: TimeInterval = 0
    var challengeResponses: [(String, ChallengeChoice)] = []
    var stateChanges = 0
    var accessRequestIDs: [String] = []

    func hubCheck(_ subject: Subject, onPending: @escaping @MainActor () -> Void) async -> Decision? {
        guard hubPaired else { return nil }
        if checkDelay > 0 {
            onPending()
            try? await Task.sleep(for: .seconds(checkDelay))
        }
        var d = decision
        d.subjectKey = subject.key
        return d
    }

    func hubChallengeResponse(subject: Subject, checkID: String?, choice: ChallengeChoice) {
        challengeResponses.append((subject.key, choice))
    }

    func hubAccessRequest(id: String, subject: Subject, checkID: String?, message: String?) async throws
        -> AccessRequestCreated
    {
        accessRequestIDs.append(id)
        return AccessRequestCreated(
            requestID: "r1", status: .pending, expiresAt: ProtocolDate.parse("2026-12-03T19:04:10.000Z")!)
    }

    func hubStateChanged() { stateChanges += 1 }
}

/// End-to-end over a real localhost socket: ExtensionServer + ExtensionHub + URLSessionWebSocketTask.
@MainActor
final class ExtensionServerTests: XCTestCase {
    var server: ExtensionServer!
    var hub: ExtensionHub!
    var delegate: FakeHubDelegate!
    var port: UInt16 = 0

    override func setUp() async throws {
        delegate = FakeHubDelegate()
        let hub = ExtensionHub(token: "secret", appVersion: "1.0.0", bundledExtensionVersion: "1.0.2")
        hub.delegate = delegate
        self.hub = hub
        server = ExtensionServer(policy: .oneOf(ExtensionProtocol.origins), firstMessageTimeout: 0.5) { e in
            hub.handle(e)
        }
        hub.send = { [server] d, id in server?.send(d, to: id) }
        hub.close = { [server] id, code in server?.close(id, code: code) }
        port = try await server.start(port: 0)
    }

    override func tearDown() async throws { server.stop() }

    func socket(origin: String? = ExtensionProtocol.origin) -> URLSessionWebSocketTask {
        var r = URLRequest(url: URL(string: "ws://127.0.0.1:\(port)/ext/v1")!)
        if let origin { r.setValue(origin, forHTTPHeaderField: "Origin") }
        let t = URLSession.shared.webSocketTask(with: r)
        t.resume()
        return t
    }

    func send(_ t: URLSessionWebSocketTask, _ v: JSONValue) async throws {
        try await t.send(.string(String(decoding: JSONCoding.encoder.encode(v), as: UTF8.self)))
    }

    func receive(_ t: URLSessionWebSocketTask) async throws -> JSONValue {
        guard case .string(let s) = try await t.receive() else { throw URLError(.badServerResponse) }
        return try JSONDecoder().decode(JSONValue.self, from: Data(s.utf8))
    }

    func hello(_ t: URLSessionWebSocketTask, token: String = "secret") async throws {
        var m = try contract("extension/v1/hello.json")["message"]!.objectValue!
        m["token"] = .string(token)
        try await send(t, .object(m))
    }

    func testHelloAndCheck() async throws {
        let t = socket()
        defer { t.cancel() }
        try await hello(t)
        let ack = try await receive(t)
        XCTAssertEqual(ack["type"], "hello_ack")
        XCTAssertEqual(ack["reply_to"], "1")
        XCTAssertEqual(ack["extension_version"], "1.0.2")
        XCTAssertEqual(ack["paired"], true)
        XCTAssertEqual(hub.instances.count, 1)

        try await send(t, try contract("extension/v1/check.json")["message"]!)
        let d = try await receive(t)
        XCTAssertEqual(d["type"], "decision")
        XCTAssertEqual(d["reply_to"], "2")
        XCTAssertEqual(d["tab_id"], 812)
        XCTAssertEqual(d["decision"], "allow")
        XCTAssertNil(d["reason"])
        XCTAssertEqual(d["subject_key"], "web:https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    }

    func testPendingThenDecision() async throws {
        delegate.checkDelay = 0.2
        delegate.decision.value = .block
        let t = socket()
        defer { t.cancel() }
        try await hello(t)
        _ = try await receive(t)
        try await send(t, try contract("extension/v1/check.json")["message"]!)
        let p = try await receive(t)
        XCTAssertEqual(p["decision"], "pending")
        XCTAssertNil(p["reply_to"])
        let d = try await receive(t)
        XCTAssertEqual(d["decision"], "block")
    }

    func testStateAndFocusedTab() async throws {
        let t = socket()
        defer { t.cancel() }
        try await hello(t)
        _ = try await receive(t)
        try await send(t, try contract("extension/v1/state.json")["message"]!)
        try await send(t, try contract("extension/v1/challenge_response.json")["message"]!)
        let ack = try await receive(t)
        XCTAssertEqual(ack, ["type": "ack", "reply_to": "3"])
        XCTAssertEqual(hub.focusedTab?.tabID, 812)
        XCTAssertNotNil(hub.lastFocusedReportAt)
        XCTAssertEqual(delegate.challengeResponses.first?.1, .goBack)

        try await send(t, try contract("extension/v1/access_request.json")["message"]!)
        let ar = try await receive(t)
        XCTAssertEqual(ar["type"], "access_request_ack")
        XCTAssertEqual(ar["request_id"], "r1")
        // The stable extension ID reaches the server, so a retry does not make a second request.
        XCTAssertEqual(delegate.accessRequestIDs, ["0193a6c7-0000-7000-8000-000000000003"])

        try await send(t, try contract("extension/v1/state-media-tabs.json")["message"]!)
        try await Task.sleep(for: .milliseconds(200))
        XCTAssertEqual(hub.focusedTab?.tabID, 820)
        XCTAssertEqual(
            hub.mediaSubjects(onScreenKey: nil).map(\.key), ["web:https://www.youtube.com/watch?v=dQw4w9WgXcQ"])

        try await send(t, try contract("extension/v1/state-unfocused.json")["message"]!)
        try await send(t, try contract("extension/v1/heartbeat.json")["message"]!)
        try await Task.sleep(for: .milliseconds(200))
        XCTAssertEqual(hub.focusedTab?.tabID, nil)
    }

    func testNotPaired() async throws {
        delegate.hubPaired = false
        let t = socket()
        defer { t.cancel() }
        try await hello(t)
        let ack = try await receive(t)
        XCTAssertEqual(ack["paired"], false)
        try await send(t, try contract("extension/v1/check.json")["message"]!)
        let e = try await receive(t)
        XCTAssertEqual(e["type"], "error")
        XCTAssertEqual(e["code"], "not_paired")
    }

    func testBadTokenCloses4401() async throws {
        let t = socket()
        try await hello(t, token: "wrong")
        do {
            _ = try await receive(t)
            XCTFail("socket stays open")
        } catch {
            XCTAssertEqual(t.closeCode.rawValue, 4401)
        }
        XCTAssertTrue(hub.instances.isEmpty)
    }

    func testPolicyInstalledExtensionHasEmptyToken() async throws {
        let t = socket()
        try await hello(t, token: ExtensionProtocol.policyToken)
        let ack = try await receive(t)
        XCTAssertEqual(ack["type"], "hello_ack")
    }

    func testMessageBeforeHelloCloses() async throws {
        let t = socket()
        try await send(t, try contract("extension/v1/heartbeat.json")["message"]!)
        do {
            _ = try await receive(t)
            XCTFail("socket stays open")
        } catch {
            XCTAssertEqual(t.closeCode.rawValue, 4401)
        }
    }

    func testStoreExtensionOriginAccepted() async throws {
        let t = socket(origin: "chrome-extension://\(ExtensionProtocol.storeExtensionID)")
        try await hello(t, token: ExtensionProtocol.policyToken)
        let ack = try await receive(t)
        XCTAssertEqual(ack["type"], "hello_ack")
    }

    func testWrongOriginRejected() async throws {
        for origin in ["chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "https://evil.example", nil] {
            let t = socket(origin: origin)
            do {
                try await hello(t)
                _ = try await receive(t)
                XCTFail("accepted origin \(origin ?? "none")")
            } catch {}
            t.cancel()
        }
        XCTAssertTrue(hub.instances.isEmpty)
    }

    func testCloseRemovesInstance() async throws {
        let t = socket()
        try await hello(t)
        _ = try await receive(t)
        XCTAssertEqual(hub.instances.count, 1)
        t.cancel(with: .normalClosure, reason: nil)
        for _ in 0..<40 where !hub.instances.isEmpty { try await Task.sleep(for: .milliseconds(50)) }
        XCTAssertTrue(hub.instances.isEmpty)
    }

    func testBroadcastRecheck() async throws {
        let t = socket()
        defer { t.cancel() }
        try await hello(t)
        _ = try await receive(t)
        hub.broadcast(.recheck(subjectKeys: ["web:https://x.com/"], all: false))
        let m = try await receive(t)
        XCTAssertEqual(m, ["type": "recheck", "subject_keys": .array(["web:https://x.com/"])])
    }
}
