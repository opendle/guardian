import Foundation
import XCTest

@testable import PCKit

private let repoRoot = URL(fileURLWithPath: #filePath)
    .deletingLastPathComponent()
    .deletingLastPathComponent()
    .deletingLastPathComponent()

private func loadContract(_ path: String) throws -> JSONValue {
    let data = try Data(contentsOf: repoRoot.appendingPathComponent("contracts/\(path)"))
    return try JSONDecoder().decode(JSONValue.self, from: data)
}

final class ContractTests: XCTestCase {
    func testPairIPadOSContract() throws {
        let contract = try loadContract("device/v1/pair-ipados.json")
        let reqJSON = try XCTUnwrap(contract["request"])
        let req = try reqJSON.decode(PairRequest.self)
        XCTAssertEqual(req.platform, "ipados")
        XCTAssertEqual(req.hardwareModel, "iPad16,6")
        XCTAssertEqual(try JSONValue(encoding: req), reqJSON)

        let bodyJSON = try XCTUnwrap(contract["response"]?["body"])
        let res = try bodyJSON.decode(PairResponse.self)
        XCTAssertEqual(res.deviceName, "Alice iPad")
        XCTAssertEqual(res.kid.name, "Alice")
        XCTAssertEqual(try JSONValue(encoding: res), bodyJSON)
    }

    func testExtensionInboundContractsOnIOS() throws {
        let dir = repoRoot.appendingPathComponent("contracts/extension/v1")
        let names = try FileManager.default.contentsOfDirectory(atPath: dir.path).sorted()
        var inboundCount = 0
        for name in names {
            let c = try loadContract("extension/v1/\(name)")
            guard c["direction"]?.stringValue == "ext_to_app" else { continue }
            inboundCount += 1
            let msg = try XCTUnwrap(c["message"])
            let decoded = try ExtInbound.decode(JSONCoding.encoder.encode(msg))
            if case .unknown = decoded {
                XCTFail("\(name) decoded as unknown")
            }
        }
        XCTAssertGreaterThanOrEqual(inboundCount, 6)
    }

    func testExtensionOutboundContractsOnIOS() throws {
        let expected: [String: ExtOutbound] = [
            "hello_ack.json": .helloAck(
                replyTo: "1", appVersion: "1.0.0", extensionVersion: "1.0.0", paired: true, pendingUIDelayMs: 400),
            "decision.json": .decision(
                replyTo: "2", tabID: 812, subjectKey: "web:https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                decision: .allow, reason: "Science and engineering video. Enjoy!", source: "llm",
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

        let dir = repoRoot.appendingPathComponent("contracts/extension/v1")
        let names = try FileManager.default.contentsOfDirectory(atPath: dir.path).sorted()
        var checked: Set<String> = []
        for name in names {
            let c = try loadContract("extension/v1/\(name)")
            guard c["direction"]?.stringValue == "app_to_ext" else { continue }
            checked.insert(name)
            let msg = try XCTUnwrap(c["message"])
            XCTAssertEqual(expected[name]?.json, msg, name)
        }
        XCTAssertEqual(checked, Set(expected.keys))
    }
}
