import XCTest

@testable import PCKit

let repoRoot = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent()

func contract(_ path: String) throws -> JSONValue {
    let data = try Data(contentsOf: repoRoot.appendingPathComponent("contracts/\(path)"))
    return try JSONDecoder().decode(JSONValue.self, from: data)
}

/// Decodes `value` as T, encodes it again, and checks the JSON is the same.
func assertRoundTrip<T: Codable>(
    _ type: T.Type, _ value: JSONValue?, file: StaticString = #filePath, line: UInt = #line
) throws {
    let value = try XCTUnwrap(value, file: file, line: line)
    let decoded = try value.decode(T.self)
    let again = try JSONValue(encoding: decoded)
    XCTAssertEqual(again, value, file: file, line: line)
}

final class DeviceContractTests: XCTestCase {
    func testPair() throws {
        let c = try contract("device/v1/pair.json")
        try assertRoundTrip(PairRequest.self, c["request"])
        try assertRoundTrip(PairResponse.self, c["response"]?["body"])
        let r = try XCTUnwrap(c["response"]?["body"]).decode(PairResponse.self)
        XCTAssertEqual(r.kid.name, "Alice")
        let req = PairRequest(code: "7KQM-4XPN", osVersion: "27.2", clientVersion: "1.0.0", hardwareModel: "Mac15,12")
        XCTAssertEqual(try JSONValue(encoding: req), c["request"])
    }

    func testPairIPadOS() throws {
        let c = try contract("device/v1/pair-ipados.json")
        try assertRoundTrip(PairRequest.self, c["request"])
        try assertRoundTrip(PairResponse.self, c["response"]?["body"])
        let req = PairRequest(
            code: "7KQM-4XPN", platform: "ipados", osVersion: "27.0", clientVersion: "1.0.1", hardwareModel: "iPad16,6")
        XCTAssertEqual(try JSONValue(encoding: req), c["request"])
    }

    func testPairInvalid() throws {
        let c = try contract("device/v1/pair-invalid.json")
        try assertRoundTrip(PairRequest.self, c["request"])
        let e = try XCTUnwrap(c["response"]?["body"]).decode(ErrorBody.self)
        XCTAssertEqual(e.error.code, "code_invalid")
    }

    func testConfig() throws {
        let c = try contract("device/v1/config.json")
        try assertRoundTrip(DeviceConfig.self, c["response"]?["body"])
        let cfg = try XCTUnwrap(c["response"]?["body"]).decode(DeviceConfig.self)
        XCTAssertEqual(cfg.timing.pendingUIDelayMs, 400)
        XCTAssertEqual(cfg.timing.maxTTLSeconds, 3600)
        XCTAssertTrue(cfg.hasUnlockStatus)
        XCTAssertNil(cfg.updatedUnlock(UnlockState(startedAt: t0, minutes: 5), now: t0))
        XCTAssertEqual(cfg.offlineDefaultAction, .challenge)
        XCTAssertEqual(cfg.processes.first, WatchedProcess(name: "claude", label: "Claude Code"))
    }

    func testConfigDefaultsForMissingTiming() throws {
        let v: JSONValue = [
            "config_version": 1, "device": ["id": "d", "name": "n"], "kid": ["id": "k", "name": "K"], "timing": [:],
            "offline_default_action": "block",
        ]
        let cfg = try v.decode(DeviceConfig.self)
        XCTAssertEqual(cfg.timing, Timing())
        let state = UnlockState(startedAt: t0, minutes: 5)
        XCTAssertEqual(cfg.updatedUnlock(state, now: t0), state)
        XCTAssertEqual(cfg.processes, [])
    }

    func testChecks() throws {
        for name in ["check-app", "check-app-browser", "check-app-process", "check-web-youtube", "check-llm-timeout"] {
            let c = try contract("device/v1/\(name).json")
            try assertRoundTrip(CheckRequest.self, c["request"])
            try assertRoundTrip(CheckResponse.self, c["response"]?["body"])
        }
        let c = try contract("device/v1/check-llm-timeout.json")
        let r = try XCTUnwrap(c["response"]?["body"]).decode(CheckResponse.self)
        XCTAssertTrue(r.llmPending)
        XCTAssertNil(r.reason)
        let req = try XCTUnwrap(c["request"]).decode(CheckRequest.self)
        XCTAssertEqual(req.subject.key, r.subjectKey)
    }

    func testAppSubjectKey() throws {
        let c = try contract("device/v1/check-app.json")
        let req = try XCTUnwrap(c["request"]).decode(CheckRequest.self)
        XCTAssertEqual(req.subject.key, "app:com.openai.chat")
        XCTAssertEqual(
            try JSONValue(encoding: Subject.app(bundleID: "com.openai.chat", name: "ChatGPT", windowTitle: "New chat")),
            c["request"]?["subject"])
        let b = try contract("device/v1/check-app-browser.json")
        XCTAssertEqual(
            try JSONValue(
                encoding: Subject.app(
                    bundleID: "com.duckduckgo.macos.browser", name: "DuckDuckGo", windowTitle: "DuckDuckGo",
                    isBrowser: true)),
            b["request"]?["subject"])
        let p = try contract("device/v1/check-app-process.json")
        let s = Subject.app(
            bundleID: "com.googlecode.iterm2", name: "iTerm2", windowTitle: "claude",
            process: WatchedProcess(name: "claude", label: "Claude Code"))
        XCTAssertEqual(try JSONValue(encoding: s), p["request"]?["subject"])
        XCTAssertEqual(s.key, p["response"]?["body"]?["subject_key"]?.stringValue)
    }

    func testUsage() throws {
        let c = try contract("device/v1/usage.json")
        try assertRoundTrip(UsageRequest.self, c["request"])
        try assertRoundTrip(AcceptedResponse.self, c["response"]?["body"])
        let bg = try contract("device/v1/usage-background.json")
        try assertRoundTrip(UsageRequest.self, bg["request"])
        let req = try XCTUnwrap(bg["request"]).decode(UsageRequest.self)
        XCTAssertEqual(req.segments.map(\.background), [false, true])
    }

    func testEvents() throws {
        let c = try contract("device/v1/events.json")
        try assertRoundTrip(EventsRequest.self, c["request"])
        let req = try XCTUnwrap(c["request"]).decode(EventsRequest.self)
        let started = try req.events[0].data.decode(StartedData.self)
        XCTAssertFalse(started.previousRun.cleanExit)
        XCTAssertEqual(try JSONValue(encoding: started), req.events[0].data)
        XCTAssertEqual(req.events[2].data["reason"]?.stringValue, StopReason.shutdown.rawValue)
    }

    func testHeartbeat() throws {
        let c = try contract("device/v1/heartbeat.json")
        try assertRoundTrip(HeartbeatRequest.self, c["request"])
        try assertRoundTrip(HeartbeatResponse.self, c["response"]?["body"])
    }

    func testUnlock() throws {
        let c = try contract("device/v1/unlock.json")
        try assertRoundTrip(UnlockRequest.self, c["request"])
        try assertRoundTrip(UnlockResponse.self, c["response"]?["body"])
        XCTAssertEqual(try XCTUnwrap(c["response"]?["body"]).decode(UnlockResponse.self).minutes, 15)
    }

    func testChallengeResponse() throws {
        let c = try contract("device/v1/challenge-response.json")
        try assertRoundTrip(ChallengeResponseRequest.self, c["request"])
    }

    func testAccessRequests() throws {
        let c = try contract("device/v1/access-request.json")
        try assertRoundTrip(AccessRequestCreate.self, c["request"])
        try assertRoundTrip(AccessRequestCreated.self, c["response"]?["body"])
        let g = try contract("device/v1/access-request-get.json")
        try assertRoundTrip(AccessRequestStatus.self, g["response"]?["body"])
    }

    func testMessageRespond() throws {
        let c = try contract("device/v1/message-respond.json")
        try assertRoundTrip(MessageRespondRequest.self, c["request"])
        try assertRoundTrip(MessageRespondResponse.self, c["response"]?["body"])
        let res = try XCTUnwrap(c["response"]?["body"]).decode(MessageRespondResponse.self)
        XCTAssertEqual(res.status, .replied)
    }

    func testErrorRevoked() throws {
        let c = try contract("device/v1/error-revoked.json")
        XCTAssertEqual(try XCTUnwrap(c["response"]?["body"]).decode(ErrorBody.self).error.code, "device_revoked")
    }

    func testStream() throws {
        let c = try contract("device/v1/stream.json")
        guard case .array(let events) = c["events"] else { return XCTFail("no events") }
        let decoded = try events.map { e in
            try StreamEvent(
                event: XCTUnwrap(e["event"]?.stringValue), data: JSONCoding.encoder.encode(XCTUnwrap(e["data"])))
        }
        XCTAssertEqual(
            decoded[0], .hello(configVersion: 42, serverTime: ProtocolDate.parse("2026-12-03T18:00:02.000Z")))
        XCTAssertEqual(decoded[1], .invalidateCache(keys: ["web:https://www.youtube.com/watch?v=xyz123"], all: false))
        XCTAssertEqual(decoded[2], .invalidateCache(keys: [], all: true))
        XCTAssertEqual(decoded[3], .configChanged(configVersion: 43))
        guard case .requestResolved(let s) = decoded[4] else { return XCTFail() }
        XCTAssertEqual(s.status, .approved)
        XCTAssertEqual(s.grant?.scope.kind, "app")
        guard case .message(let m) = decoded[5] else { return XCTFail() }
        XCTAssertEqual(m.senderName, "Vincent")
        XCTAssertEqual(m.body, "Dinner in 5 minutes!")
        XCTAssertEqual(decoded[6], .messageDismissed(messageID: "0193a6c7-0000-7000-8000-000000000010"))
        XCTAssertEqual(decoded[7], .unpaired)
    }

    func testDates() {
        let s = "2026-12-03T18:04:05.123Z"
        XCTAssertEqual(ProtocolDate.string(ProtocolDate.parse(s)!), s)
        XCTAssertEqual(ProtocolDate.string(ProtocolDate.parse("2026-12-03T18:04:05Z")!), "2026-12-03T18:04:05.000Z")
        XCTAssertEqual(ProtocolDate.string(Date(timeIntervalSince1970: 0.9996)), "1970-01-01T00:00:01.000Z")
    }
}

final class ExtensionContractTests: XCTestCase {
    func files(_ direction: String) throws -> [(String, JSONValue)] {
        let dir = repoRoot.appendingPathComponent("contracts/extension/v1")
        return try FileManager.default.contentsOfDirectory(atPath: dir.path).sorted().compactMap { name in
            let c = try contract("extension/v1/\(name)")
            guard c["direction"]?.stringValue == direction else { return nil }
            return (name, try XCTUnwrap(c["message"]))
        }
    }

    func testInbound() throws {
        let all = try files("ext_to_app")
        XCTAssertGreaterThanOrEqual(all.count, 6)
        for (name, m) in all {
            let decoded = try ExtInbound.decode(JSONCoding.encoder.encode(m))
            if case .unknown = decoded { XCTFail("\(name) decodes as unknown") }
        }
        let state = try ExtInbound.decode(JSONCoding.encoder.encode(contract("extension/v1/state.json")["message"]))
        guard case .state(true, let tab?, []) = state else { return XCTFail() }
        XCTAssertEqual(tab.tabID, 812)
        XCTAssertTrue(tab.mediaPlaying)
        XCTAssertEqual(tab.subject.key, "web:https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        XCTAssertEqual(tab.subject.fields["meta"]?["channel_name"], "Mark Rober")
        let unfocused = try ExtInbound.decode(
            JSONCoding.encoder.encode(contract("extension/v1/state-unfocused.json")["message"]))
        XCTAssertEqual(unfocused, .state(windowFocused: false, tab: nil))
        let media = try ExtInbound.decode(
            JSONCoding.encoder.encode(contract("extension/v1/state-media-tabs.json")["message"]))
        guard case .state(true, let front?, let tabs) = media else { return XCTFail() }
        XCTAssertFalse(front.mediaPlaying)
        XCTAssertEqual(tabs.map(\.tabID), [812])
        XCTAssertEqual(tabs.first?.mediaPlaying, true)
        let ar = try ExtInbound.decode(
            JSONCoding.encoder.encode(contract("extension/v1/access_request.json")["message"]))
        guard case .accessRequest(_, _, let requestID, _, _, _) = ar else { return XCTFail() }
        XCTAssertEqual(requestID, "0193a6c7-0000-7000-8000-000000000003")
    }

    func testOutbound() throws {
        let expected: [String: ExtOutbound] = [
            "hello_ack.json": .helloAck(
                replyTo: "1", appVersion: "1.0.0", extensionVersion: "1.0.0", paired: true, pendingUIDelayMs: 400),
            "decision.json": .decision(
                replyTo: "2", tabID: 812, subjectKey: "web:https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                decision: .allow,
                reason: "Science and engineering video. Enjoy!", source: "llm",
                checkID: "0193a6c3-0000-7000-8000-000000000002"),
            "decision-pending.json": .decision(
                replyTo: nil, tabID: 812, subjectKey: "web:https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                decision: .pending, reason: nil, source: nil, checkID: nil),
            "ack.json": .ack(replyTo: "3"),
            "access_request_ack.json": .accessRequestAck(
                replyTo: "4", requestID: "0193a6c7-0000-7000-8000-000000000002", status: .pending,
                expiresAt: ProtocolDate.parse("2026-12-03T19:04:10.000Z")!),
            "request_resolved.json": .requestResolved(
                AccessRequestStatus(
                    requestID: "0193a6c7-0000-7000-8000-000000000002", status: .approved,
                    grant: Grant(
                        endsAt: ProtocolDate.parse("2026-12-03T18:40:00.000Z")!,
                        scope: GrantScope(kind: "domain", value: "roblox.com", label: "roblox.com")))),
            "recheck.json": .recheck(subjectKeys: nil, all: true),
            "reload.json": .reload(extensionVersion: "1.0.1"),
            "error.json": .error(replyTo: "2", code: "not_paired", message: "The Mac app is not paired."),
        ]
        let all = try files("app_to_ext")
        XCTAssertEqual(Set(all.map(\.0)), Set(expected.keys), "every app_to_ext contract has an encoder test")
        for (name, m) in all {
            XCTAssertEqual(expected[name]?.json, m, name)
        }
    }

    func testExtensionIDMatchesDoc() throws {
        let doc = try String(contentsOf: repoRoot.appendingPathComponent("docs/extension-protocol.md"), encoding: .utf8)
        XCTAssertTrue(doc.contains("EXTENSION_ID = \(ExtensionProtocol.extensionID)"))
        XCTAssertTrue(doc.contains("STORE_EXTENSION_ID = \(ExtensionProtocol.storeExtensionID)"))
    }

    func testExtensionIDMatchesManifestKey() throws {
        let url = repoRoot.appendingPathComponent("extension/public/manifest.json")
        guard let data = try? Data(contentsOf: url) else { throw XCTSkip("no manifest") }
        let key = try XCTUnwrap(JSONDecoder().decode(JSONValue.self, from: data)["key"]?.stringValue)
        XCTAssertEqual(ExtensionID.fromManifestKey(key), ExtensionProtocol.extensionID)
    }
}
