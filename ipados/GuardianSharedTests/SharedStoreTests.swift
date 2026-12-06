import Foundation
import PCKit
import XCTest

@testable import GuardianShared

final class SharedStoreTests: XCTestCase {
    private var tempDir: URL!
    private var container: SharedContainer!

    override func setUpWithError() throws {
        tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("guardian-ipados-tests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        container = SharedContainer(directory: tempDir, useFileTokenStorage: true)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: tempDir)
    }

    func testPairingPersistenceAndClearPreservesServerURL() throws {
        let store = container.pairingStore
        XCTAssertNil(store.load())

        let record = PairingRecord(
            serverURL: URL(string: "https://guardian.example.com")!,
            deviceID: "dev-1",
            deviceName: "Alice iPad",
            kidName: "Alice",
            token: "dt_secret_token")
        store.save(record)

        XCTAssertEqual(store.load(), record)
        XCTAssertEqual(store.lastServerURL, "https://guardian.example.com")

        let attrs = try FileManager.default.attributesOfItem(atPath: container.tokenFileURL.path)
        XCTAssertEqual(attrs[.posixPermissions] as? Int, 0o600)

        store.update(kidName: "Alicia", deviceName: "Alicia iPad Pro")
        let updated = try XCTUnwrap(store.load())
        XCTAssertEqual(updated.kidName, "Alicia")
        XCTAssertEqual(updated.deviceName, "Alicia iPad Pro")
        XCTAssertEqual(updated.token, "dt_secret_token")

        store.clear()
        XCTAssertNil(store.load())
        XCTAssertEqual(store.lastServerURL, "https://guardian.example.com")
    }

    func testUnlockPersistence() throws {
        let store = container.unlockStore
        XCTAssertNil(store.load())

        let started = Date(timeIntervalSince1970: 1_700_000_000)
        let state = UnlockState(startedAt: started, minutes: 20)
        store.save(state)

        let loaded = try XCTUnwrap(store.load())
        XCTAssertEqual(loaded, state)
        XCTAssertTrue(loaded.isActive(now: started + 60))
        XCTAssertFalse(loaded.isActive(now: started + 20 * 60 + 1))

        store.delete()
        XCTAssertNil(store.load())
    }

    func testShieldPolicyStoreRoundTrip() throws {
        let store = FileShieldPolicyStore(container: container, notifyOnWrite: false)
        let initial = store.load()
        XCTAssertEqual(initial.capabilities, [.safariWeb])
        XCTAssertTrue(initial.bindings.isEmpty)

        let t1 = ProtocolDate.rounded(Date(timeIntervalSince1970: 1_765_000_000))
        let binding1 = AppShieldBinding(
            id: "b1", groupID: "g-games", label: "Games", opaqueSelectionData: Data([0x01, 0x02, 0x03]), updatedAt: t1)
        store.upsert(binding1)

        var loaded = store.load()
        XCTAssertEqual(loaded.bindings, [binding1])

        let t2 = ProtocolDate.rounded(Date(timeIntervalSince1970: 1_765_000_120))
        let updatedBinding = AppShieldBinding(
            id: "b1", groupID: "g-games", label: "All Games", opaqueSelectionData: Data([0x04]), updatedAt: t2)
        store.upsert(updatedBinding)

        loaded = store.load()
        XCTAssertEqual(loaded.bindings, [updatedBinding])

        var snapshot = loaded
        snapshot.capabilities.insert(.nativeAppShields)
        snapshot.capabilities.insert(.apnsPush)
        store.save(snapshot)

        let reloaded = store.load()
        XCTAssertEqual(reloaded.capabilities, [.safariWeb, .nativeAppShields, .apnsPush])

        store.remove(id: "b1")
        XCTAssertTrue(store.load().bindings.isEmpty)

        store.clear()
        XCTAssertEqual(store.load().capabilities, [.safariWeb])
    }

    func testNativeBridgeWireFormat() throws {
        let pollLow = try NativeIncoming.decode(object: ["type": "poll", "timeout_ms": 5])
        XCTAssertEqual(pollLow, .poll(timeoutMs: 100))

        let pollHigh = try NativeIncoming.decode(object: ["type": "poll", "timeout_ms": 99_999])
        XCTAssertEqual(pollHigh, .poll(timeoutMs: 30_000))

        let pollDefault = try NativeIncoming.decode(object: ["type": "poll"])
        XCTAssertEqual(pollDefault, .poll(timeoutMs: 20_000))

        let eventsOnly = NativeReply(reply: nil, events: [.recheck(subjectKeys: nil, all: true)]).dictionary()
        XCTAssertNil(eventsOnly["reply"])
        let events = try XCTUnwrap(eventsOnly["events"] as? [[String: Any]])
        XCTAssertEqual(events.count, 1)
        XCTAssertEqual(events[0]["type"] as? String, "recheck")

        let withReply = NativeReply(reply: .ack(replyTo: "req-1"), events: []).dictionary()
        let reply = try XCTUnwrap(withReply["reply"] as? [String: Any])
        XCTAssertEqual(reply["type"] as? String, "ack")
        XCTAssertEqual(reply["reply_to"] as? String, "req-1")
        XCTAssertEqual((withReply["events"] as? [Any])?.count, 0)
    }

    func testOutboxPrunesEmptyURLWebSegments() {
        var outbox = Outbox()
        let now = Date()
        outbox.add(UsageSegment(id: "bad", subject: .web(url: "", title: ""), startedAt: now, endedAt: now, open: true))
        outbox.add(
            UsageSegment(
                id: "ok", subject: .web(url: "https://example.com/", title: "Example"), startedAt: now, endedAt: now,
                open: true))
        outbox.prune(now: now)
        XCTAssertEqual(outbox.segmentBatch().map(\.value.id), ["ok"])
    }
}
