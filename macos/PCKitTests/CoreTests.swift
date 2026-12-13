import XCTest

@testable import PCKit

let t0 = Date(timeIntervalSince1970: 1_800_000_000)

func response(_ key: String, _ d: DecisionValue, ttl: Double = 300, id: String = "c1") -> CheckResponse {
    CheckResponse(
        checkID: id, subjectKey: key, decision: d, source: "rule", reason: "r", ttlSeconds: ttl, llmPending: false)
}

final class DecisionCacheTests: XCTestCase {
    func testFreshUntilTTL() {
        var c = DecisionCache()
        c.store(response("app:a", .block, ttl: 300), forKey: "app:a", now: t0, maxTTL: 900)
        XCTAssertEqual(c.fresh("app:a", now: t0 + 299)?.value, .block)
        XCTAssertNil(c.fresh("app:a", now: t0 + 300))
        XCTAssertNil(c.fresh("app:b", now: t0))
    }

    func testExactKeyOnly() {
        var c = DecisionCache()
        c.store(response("web:https://x.com/a", .allow), forKey: "web:https://x.com/a", now: t0, maxTTL: 900)
        XCTAssertNil(c.fresh("web:https://x.com/b", now: t0))
        XCTAssertNil(c.fresh("web:https://x.com/a?b=1", now: t0))
    }

    func testTTLCappedByMax() {
        var c = DecisionCache()
        c.store(response("app:a", .allow, ttl: 5000), forKey: "app:a", now: t0, maxTTL: 900)
        XCTAssertNotNil(c.fresh("app:a", now: t0 + 899))
        XCTAssertNil(c.fresh("app:a", now: t0 + 900))
    }

    func testFallbackUsesStaleServerAnswer() {
        var c = DecisionCache()
        c.store(response("app:a", .allow, ttl: 60, id: "c9"), forKey: "app:a", now: t0, maxTTL: 900)
        let d = c.fallback("app:a", now: t0 + 3600, staleMax: 86400, offlineDefault: .block)
        XCTAssertEqual(d.value, .allow)
        XCTAssertEqual(d.source, "default")
        XCTAssertNil(d.checkID)
        XCTAssertEqual(c.fresh("app:a", now: t0 + 3600 + 59)?.value, .allow)
        XCTAssertNil(c.fresh("app:a", now: t0 + 3600 + 60))
        // The stale age counts from the server answer, not from the fallback.
        let late = c.fallback("app:a", now: t0 + 86400, staleMax: 86400, offlineDefault: .block)
        XCTAssertEqual(late.value, .block)
    }

    func testFallbackOfflineDefault() {
        var c = DecisionCache()
        let d = c.fallback("app:x", now: t0, staleMax: 86400, offlineDefault: .challenge)
        XCTAssertEqual(d, Decision(subjectKey: "app:x", value: .challenge, source: "default"))
        // An offline default is never reused as a stale answer.
        let d2 = c.fallback("app:x", now: t0 + 120, staleMax: 86400, offlineDefault: .block)
        XCTAssertEqual(d2.value, .block)
    }

    func testOnlyRestrictionsShowReasons() {
        var d = Decision(subjectKey: "app:a", value: .challenge, source: "llm", reason: "  ")
        XCTAssertFalse(d.kidReason?.isEmpty ?? true)
        d.reason = "You used your game time."
        XCTAssertEqual(d.kidReason, d.reason)
        d.continued = true
        XCTAssertNil(d.kidReason)
        d.value = .allow
        XCTAssertNil(d.kidReason)
        d.value = .block
        XCTAssertEqual(d.kidReason, d.reason)
    }

    func testExpiredGrantDoesNotExtendOffline() {
        var cache = DecisionCache()
        var grant = response("app:a", .allow, ttl: 60)
        grant.source = "grant"
        cache.store(grant, forKey: "app:a", now: t0, maxTTL: 3600)
        let offline = cache.fallback("app:a", now: t0 + 61, staleMax: 86400, offlineDefault: .challenge)
        XCTAssertEqual(offline.value, .challenge)
        XCTAssertEqual(offline.kidReason, "Guardian could not reach the server.")
    }

    func testContinuedChallenge() {
        var c = DecisionCache()
        c.store(response("app:a", .challenge), forKey: "app:a", now: t0, maxTTL: 900)
        XCTAssertEqual(c.fresh("app:a", now: t0)?.effective, .challenge)
        c.markContinued("app:a")
        XCTAssertEqual(c.fresh("app:a", now: t0)?.effective, .allow)
        c.invalidate(["app:a"], now: t0 + 1)
        XCTAssertNil(c.fresh("app:a", now: t0 + 1))
    }

    func testInvalidateKeepsStale() {
        var c = DecisionCache()
        c.store(response("app:a", .allow), forKey: "app:a", now: t0, maxTTL: 900)
        c.store(response("app:b", .block), forKey: "app:b", now: t0, maxTTL: 900)
        XCTAssertEqual(c.invalidate(["app:a", "app:z"], now: t0 + 1), ["app:a"])
        XCTAssertNil(c.fresh("app:a", now: t0 + 1))
        XCTAssertNotNil(c.fresh("app:b", now: t0 + 1))
        XCTAssertEqual(c.fallback("app:a", now: t0 + 2, staleMax: 86400, offlineDefault: .block).value, .allow)
        XCTAssertEqual(Set(c.invalidateAll(now: t0 + 3)), ["app:a", "app:b"])
    }

    func testPrune() {
        var c = DecisionCache()
        c.store(response("app:a", .allow), forKey: "app:a", now: t0, maxTTL: 900)
        c.fallback("app:b", now: t0, staleMax: 86400, offlineDefault: .block)
        c.prune(now: t0 + 1000, staleMax: 86400)
        XCTAssertNotNil(c.entries["app:a"])
        XCTAssertNil(c.entries["app:b"])
        c.prune(now: t0 + 86400, staleMax: 86400)
        XCTAssertTrue(c.entries.isEmpty)
    }
}

final class ClockTests: XCTestCase {
    final class Box: @unchecked Sendable {
        var wall = t0
        var mono: TimeInterval = 1000
    }

    func testMonotonicClockIgnoresWallClockChanges() {
        let b = Box()
        let c = MonotonicClock(wall: { b.wall }, mono: { b.mono })
        b.wall = t0 - 86400
        b.mono += 10
        XCTAssertEqual(c.now(), t0 + 10)
    }

    func testFallbackRejectsAnswerFromTheFuture() {
        var c = DecisionCache()
        c.store(response("app:a", .allow, ttl: 60), forKey: "app:a", now: t0, maxTTL: 900)
        XCTAssertEqual(c.fallback("app:a", now: t0 - 3600, staleMax: 86400, offlineDefault: .block).value, .block)
    }

    func testPruneDropsFutureAndCapLimitsExpiry() {
        var c = DecisionCache()
        c.store(response("app:a", .allow, ttl: 900), forKey: "app:a", now: t0, maxTTL: 900)
        c.store(response("app:b", .allow, ttl: 900), forKey: "app:b", now: t0 - 86400, maxTTL: 900)
        c.prune(now: t0 - 3600, staleMax: 86400)
        XCTAssertNil(c.entries["app:a"])
        XCTAssertNotNil(c.entries["app:b"])
        var d = DecisionCache()
        d.store(response("app:a", .allow, ttl: 900), forKey: "app:a", now: t0 + 86400, maxTTL: 900)
        d.capExpiry(now: t0, maxTTL: 900)
        XCTAssertNotNil(d.fresh("app:a", now: t0 + 899))
        XCTAssertNil(d.fresh("app:a", now: t0 + 900))
    }
}

final class StopReasonHintTests: XCTestCase {
    func testHintOnlyRightBeforeExit() {
        var h = StopReasonHint()
        XCTAssertEqual(h.resolve(.signal, at: 10), .signal)
        h.note(.shutdown, at: 100)
        XCTAssertEqual(h.resolve(.signal, at: 105), .shutdown)
        XCTAssertEqual(h.resolve(.quit, at: 130), .shutdown)
        // Cancelled logout: a later quit or kill keeps its own reason.
        XCTAssertEqual(h.resolve(.quit, at: 100 + StopReasonHint.window + 1), .quit)
        XCTAssertEqual(h.resolve(.signal, at: 3600), .signal)
        XCTAssertEqual(h.resolve(.logout, at: 101), .logout)
    }
}

@MainActor
final class HoldOnceTests: XCTestCase {
    func testReleasesOnceOnDone() async {
        var n = 0
        let done = holdOnce(timeout: 0.1) { n += 1 }
        done()
        done()
        try? await Task.sleep(for: .milliseconds(200))
        XCTAssertEqual(n, 1)
    }

    func testReleasesOnTimeout() async {
        var n = 0
        _ = holdOnce(timeout: 0.05) { n += 1 }
        try? await Task.sleep(for: .milliseconds(200))
        XCTAssertEqual(n, 1)
    }
}

final class BrowserTests: XCTestCase {
    let handlers: Set<String> = [
        "com.google.Chrome", "com.apple.Safari", "com.duckduckgo.macos.browser", "org.mozilla.nightly",
        "com.microsoft.edgemac",
    ]

    func testChromeAndChromeWebApps() {
        XCTAssertTrue(Browsers.isChrome("com.google.Chrome"))
        XCTAssertTrue(Browsers.isChrome("com.google.Chrome.app.kjgfgldnnfoeklkmfkjfagphfepbbdan"))
        XCTAssertTrue(Browsers.isChrome("com.google.chrome.for.testing.app.abc"))
        XCTAssertFalse(Browsers.isChrome("com.google.Chrome.beta"))
        XCTAssertFalse(Browsers.isChrome("com.google.Chromecast"))
    }

    func testIsBrowser() {
        XCTAssertFalse(Browsers.isBrowser("com.google.Chrome", httpsHandlers: handlers))
        XCTAssertFalse(Browsers.isBrowser("com.google.Chrome.app.abc", httpsHandlers: handlers))
        XCTAssertTrue(Browsers.isBrowser("com.google.Chrome.beta", httpsHandlers: handlers))
        XCTAssertTrue(Browsers.isBrowser("com.duckduckgo.macos.browser", httpsHandlers: handlers))
        XCTAssertTrue(Browsers.isBrowser("org.mozilla.nightly", httpsHandlers: handlers))
        XCTAssertTrue(Browsers.isBrowser("com.apple.Safari.WebApp.5E2B4A1C", httpsHandlers: handlers))
        XCTAssertTrue(Browsers.isBrowser("com.microsoft.edgemac.app.abc", httpsHandlers: handlers))
        XCTAssertFalse(Browsers.isBrowser("com.apple.TextEdit", httpsHandlers: handlers))
        XCTAssertFalse(Browsers.isBrowser("com.apple.SafariX", httpsHandlers: handlers))
        let withDevApps = handlers.union(["com.t3tools.t3code", "com.openai.codex", "com.googlecode.iterm2"])
        XCTAssertFalse(Browsers.isBrowser("com.t3tools.t3code", httpsHandlers: withDevApps))
        XCTAssertFalse(Browsers.isBrowser("com.openai.codex", httpsHandlers: withDevApps))
        XCTAssertFalse(Browsers.isBrowser("com.googlecode.iterm2", httpsHandlers: withDevApps))
    }

    func testMediaAssertionPIDs() {
        let raw: [Int32: [[String: Any]]] = [
            824: [
                [
                    "AssertType": "PreventUserIdleSystemSleep", "AssertionOnBehalfOfPID": NSNumber(value: 44120),
                    "ResourcesUsed": ["audio-out", "50-C2:output"],
                ]
            ],
            500: [["AssertType": "PreventUserIdleDisplaySleep"]],
            600: [["AssertType": "PreventUserIdleSystemSleep", "AssertionOnBehalfOfPID": NSNumber(value: 601)]],
        ]
        XCTAssertEqual(MediaAssertions.pids(raw), [44120, 500])
    }
}

final class BackgroundSegmentsTests: XCTestCase {
    let a = Subject.web(url: "https://www.youtube.com/watch?v=a", title: "A")
    let b = Subject.app(bundleID: "com.apple.Music", name: "Music")

    func testOpenFlushClose() {
        let ids = Counter()
        var bg = BackgroundSegments(makeID: { ids.next() })
        let open = bg.update(subjects: [a, b], now: t0, flushInterval: 15)
        XCTAssertEqual(open.count, 2)
        XCTAssertTrue(open.allSatisfy { $0.background && $0.open })
        XCTAssertTrue(bg.update(subjects: [a, b], now: t0 + 5, flushInterval: 15).isEmpty)
        let flushed = bg.update(subjects: [a, b], now: t0 + 15, flushInterval: 15)
        XCTAssertEqual(flushed.map(\.endedAt), [t0 + 15, t0 + 15])
        let closed = bg.update(subjects: [b], now: t0 + 20, flushInterval: 15)
        XCTAssertEqual(closed.count, 1)
        XCTAssertEqual(closed.first?.subject.key, a.key)
        XCTAssertEqual(closed.first?.open, false)
        XCTAssertEqual(closed.first?.endedAt, t0 + 20)
        let end = bg.close(at: t0 + 21)
        XCTAssertEqual(end.map(\.subject.key), [b.key])
        XCTAssertTrue(bg.open.isEmpty)
    }
}

final class Counter: @unchecked Sendable {
    private var n = 0
    private let lock = NSLock()
    func next() -> String {
        lock.withLock {
            n += 1; return "s\(n)"
        }
    }
}

final class IdleTests: XCTestCase {
    let app = Subject.app(bundleID: "com.apple.TextEdit", name: "TextEdit")

    func testActiveNotIdle() {
        let r = OnScreen.evaluate(
            ActivitySample(screen: .active, subject: app, secondsSinceInput: 10, mediaPlaying: false), now: t0,
            idleSeconds: 120)
        XCTAssertEqual(r.subject, app)
        XCTAssertFalse(r.idle)
    }

    func testIdleEndsAtLastInput() {
        let r = OnScreen.evaluate(
            ActivitySample(screen: .active, subject: app, secondsSinceInput: 130, mediaPlaying: false), now: t0,
            idleSeconds: 120)
        XCTAssertNil(r.subject)
        XCTAssertTrue(r.idle)
        XCTAssertEqual(r.endAt, t0 - 130)
    }

    func testMediaPreventsIdle() {
        let r = OnScreen.evaluate(
            ActivitySample(screen: .active, subject: app, secondsSinceInput: 900, mediaPlaying: true), now: t0,
            idleSeconds: 120)
        XCTAssertEqual(r.subject, app)
        XCTAssertFalse(r.idle)
    }

    func testThreshold() {
        XCTAssertFalse(OnScreen.isIdle(secondsSinceInput: 119.9, mediaPlaying: false, idleSeconds: 120))
        XCTAssertTrue(OnScreen.isIdle(secondsSinceInput: 120, mediaPlaying: false, idleSeconds: 120))
    }

    func testLockedOrAsleepIsOffScreen() {
        for screen in [ScreenState.locked, .asleep] {
            let r = OnScreen.evaluate(
                ActivitySample(screen: screen, subject: app, secondsSinceInput: 0, mediaPlaying: true), now: t0,
                idleSeconds: 120)
            XCTAssertNil(r.subject)
            XCTAssertEqual(r.endAt, t0)
        }
    }
}

final class SegmentBuilderTests: XCTestCase {
    let a = Subject.app(bundleID: "com.a", name: "A")
    let b = Subject.app(bundleID: "com.b", name: "B")

    func builder() -> SegmentBuilder {
        nonisolated(unsafe) var n = 0
        return SegmentBuilder {
            n += 1
            return "s\(n)"
        }
    }

    func testOpenSwitchClose() {
        var sb = builder()
        let open = sb.update(subject: a, now: t0)
        XCTAssertEqual(open, [UsageSegment(id: "s1", subject: a, startedAt: t0, endedAt: t0, open: true)])
        XCTAssertEqual(sb.update(subject: a, now: t0 + 5), [])
        let sw = sb.update(subject: b, now: t0 + 10)
        XCTAssertEqual(
            sw,
            [
                UsageSegment(id: "s1", subject: a, startedAt: t0, endedAt: t0 + 10, open: false),
                UsageSegment(id: "s2", subject: b, startedAt: t0 + 10, endedAt: t0 + 10, open: true),
            ])
        XCTAssertEqual(
            sb.close(at: t0 + 12), UsageSegment(id: "s2", subject: b, startedAt: t0 + 10, endedAt: t0 + 12, open: false)
        )
        XCTAssertNil(sb.current)
    }

    func testFlushCadence() {
        var sb = builder()
        _ = sb.update(subject: a, now: t0)
        XCTAssertNil(sb.flushIfDue(now: t0 + 14, interval: 15))
        XCTAssertEqual(sb.flushIfDue(now: t0 + 15, interval: 15)?.endedAt, t0 + 15)
        XCTAssertNil(sb.flushIfDue(now: t0 + 20, interval: 15))
        XCTAssertEqual(sb.flushIfDue(now: t0 + 30, interval: 15)?.open, true)
    }

    func testIdleClosesAtLastInput() {
        var sb = builder()
        _ = sb.update(subject: a, now: t0)
        let r = OnScreen.evaluate(
            ActivitySample(screen: .active, subject: a, secondsSinceInput: 125, mediaPlaying: false), now: t0 + 200,
            idleSeconds: 120)
        let out = sb.update(subject: r.subject, now: t0 + 200, endAt: r.endAt)
        XCTAssertEqual(out.count, 1)
        XCTAssertEqual(out[0].endedAt, t0 + 75)
        XCTAssertFalse(out[0].open)
    }

    func testIdleAfterMediaClosesAtLastMedia() {
        var sb = builder()
        _ = sb.update(subject: a, now: t0, mediaPlaying: true)
        _ = sb.update(subject: a, now: t0 + 60, mediaPlaying: true)
        // Media stops (block page): idle at once, the last input was long before the segment.
        let out = sb.update(subject: nil, now: t0 + 61, endAt: t0 - 300)
        XCTAssertEqual(out[0].endedAt, t0 + 60)
        // The next segment does not inherit the media time.
        _ = sb.update(subject: b, now: t0 + 70)
        XCTAssertEqual(sb.update(subject: nil, now: t0 + 90, endAt: t0 - 300)[0].endedAt, t0 + 70)
    }

    func testEndNeverBeforeStart() {
        var sb = builder()
        _ = sb.update(subject: a, now: t0)
        let out = sb.update(subject: nil, now: t0 + 10, endAt: t0 - 50)
        XCTAssertEqual(out[0].endedAt, t0)
    }

    func testSameKeyKeepsSegmentAndUpdatesTitle() {
        var sb = builder()
        let w1 = Subject.web(url: "https://x.com/", title: "One")
        let w2 = Subject.web(url: "https://x.com/", title: "Two")
        _ = sb.update(subject: w1, now: t0)
        XCTAssertEqual(sb.update(subject: w2, now: t0 + 1), [])
        XCTAssertEqual(sb.current?.subject.title, "Two")
        XCTAssertEqual(sb.current?.id, "s1")
    }

    func testNewWindowTitleSplitsAppSegment() {
        var sb = builder()
        let doc1 = Subject.app(bundleID: "com.apple.Preview", name: "Preview", windowTitle: "Maths.pdf")
        let doc2 = Subject.app(bundleID: "com.apple.Preview", name: "Preview", windowTitle: "Lego.pdf")
        let none = Subject.app(bundleID: "com.apple.Preview", name: "Preview")
        _ = sb.update(subject: none, now: t0)
        XCTAssertEqual(sb.update(subject: doc1, now: t0 + 1), [])
        XCTAssertEqual(sb.update(subject: none, now: t0 + 2), [])
        XCTAssertEqual(sb.current?.subject.windowTitle, "Maths.pdf")
        let out = sb.update(subject: doc2, now: t0 + 5)
        XCTAssertEqual(out.map(\.id), ["s1", "s2"])
        XCTAssertEqual(out[0].subject.windowTitle, "Maths.pdf")
        XCTAssertEqual(out[0].endedAt, t0 + 5)
        XCTAssertEqual(out[1].subject.windowTitle, "Lego.pdf")
    }
}

final class OutboxTests: XCTestCase {
    func seg(_ id: String, _ start: Date, open: Bool = false) -> UsageSegment {
        UsageSegment(
            id: id, subject: .app(bundleID: "com.a", name: "A"), startedAt: start, endedAt: start + 5, open: open)
    }

    func testUpsertAndOrder() {
        var o = Outbox()
        o.add(seg("b", t0 + 10))
        o.add(seg("a", t0))
        o.add(seg("a", t0))
        XCTAssertEqual(o.count, 2)
        XCTAssertEqual(o.segmentBatch().map(\.value.id), ["a", "b"])
        XCTAssertEqual(o.segmentBatch(limit: 1).map(\.value.id), ["a"])
    }

    func testSentKeepsNewerRevision() {
        var o = Outbox()
        o.add(seg("a", t0, open: true))
        let batch = o.segmentBatch()
        o.add(seg("a", t0, open: false))
        o.sent(segments: batch)
        XCTAssertEqual(o.count, 1)
        o.sent(segments: o.segmentBatch())
        XCTAssertEqual(o.count, 0)
    }

    func testEventsAndPrune() {
        var o = Outbox()
        o.add(DeviceEvent(id: "e2", type: .wake, at: t0 + 1, sessionID: "s"))
        o.add(DeviceEvent(id: "e1", type: .sleep, at: t0, sessionID: "s"))
        o.add(seg("old", t0 - 8 * 86400))
        XCTAssertEqual(o.eventBatch().map(\.value.id), ["e1", "e2"])
        o.prune(now: t0)
        XCTAssertEqual(o.count, 2)
    }

    func testCloseOrphansAndPersist() throws {
        var o = Outbox()
        o.add(seg("a", t0, open: true))
        o.closeOrphanSegments()
        XCTAssertEqual(o.segmentBatch().first?.value.open, false)
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("outbox-\(UUID()).json")
        defer { try? FileManager.default.removeItem(at: url) }
        let store = JSONFileStore<Outbox>(url: url)
        store.save(o)
        XCTAssertEqual(store.load(), o)
    }
}

final class SupportTests: XCTestCase {
    func testSSEParser() {
        var p = SSEParser()
        var out = p.feed(Array(": ping\n\nevent: hello\ndata: {\"config_version\":1}\n".utf8))
        XCTAssertEqual(out, [])
        out = p.feed(Array("\r\nevent: x\r\ndata: a\r\ndata: b\r\n\r\n".utf8))
        XCTAssertEqual(
            out,
            [.init(event: "hello", data: "{\"config_version\":1}"), .init(event: "x", data: "a\nb")])
        out = p.feed(Array("data:no-space\n\n".utf8))
        XCTAssertEqual(out, [.init(event: "message", data: "no-space")])
    }

    func testBackoff() {
        var b = Backoff.stream
        XCTAssertEqual((0..<7).map { _ in b.next() }, [1, 2, 5, 10, 30, 30, 30])
        b.reset()
        XCTAssertEqual(b.next(), 1)
        var r = Backoff.requests
        XCTAssertEqual((0..<9).map { _ in r.next() }.last, 60)
    }

    func testPairingCode() {
        XCTAssertEqual(String.normalizedPairingCode(" 7kqm-4xpn "), "7KQM4XPN")
        XCTAssertEqual(String.displayPairingCode("7kqm4xpn"), "7KQM-4XPN")
        XCTAssertEqual(String.displayPairingCode("7kq"), "7KQ")
    }

    func testServerURL() {
        XCTAssertEqual(normalizedServerURL("pc.example.com/")?.absoluteString, "https://pc.example.com")
        XCTAssertEqual(normalizedServerURL("http://localhost:5173")?.absoluteString, "http://localhost:5173")
        XCTAssertNil(normalizedServerURL(""))
        XCTAssertNil(normalizedServerURL("ftp://x"))
    }

    func testExtensionIDFromKey() {
        XCTAssertNil(ExtensionID.fromManifestKey("%%%"))
    }
}

final class InstallerTests: XCTestCase {
    func testInstallCopiesAndKeepsToken() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent("inst-\(UUID())")
        defer { try? fm.removeItem(at: root) }
        let bundled = root.appendingPathComponent("bundle/ChromeExtension")
        try fm.createDirectory(at: bundled, withIntermediateDirectories: true)
        try Data(#"{"version":"1.0.0"}"#.utf8).write(to: bundled.appendingPathComponent("manifest.json"))
        try Data("dev".utf8).write(to: bundled.appendingPathComponent("config.json"))
        let dest = root.appendingPathComponent("support/ChromeExtension")
        let inst = ExtensionInstaller(bundled: bundled, installDir: dest)

        let token = try inst.install(port: 47801, channel: "dev")
        XCTAssertEqual(inst.installedVersion, "1.0.0")
        XCTAssertEqual(inst.readConfig(), .init(port: 47801, token: token, channel: "dev"))
        XCTAssertEqual(token.count, 43)

        try Data(#"{"version":"1.0.1"}"#.utf8).write(to: bundled.appendingPathComponent("manifest.json"))
        XCTAssertEqual(try inst.install(port: 47801, channel: "dev"), token)
        XCTAssertEqual(inst.installedVersion, "1.0.1")
        let leftovers = try fm.contentsOfDirectory(atPath: dest.deletingLastPathComponent().path)
        XCTAssertEqual(leftovers, ["ChromeExtension"])
    }

    func testInstallWithoutBundleWritesConfig() throws {
        let dest = FileManager.default.temporaryDirectory.appendingPathComponent("inst-\(UUID())/ChromeExtension")
        defer { try? FileManager.default.removeItem(at: dest.deletingLastPathComponent()) }
        let inst = ExtensionInstaller(bundled: nil, installDir: dest)
        let token = try inst.install(port: 47800, channel: "prod")
        XCTAssertEqual(inst.readConfig()?.token, token)
        XCTAssertNil(inst.installedVersion)
    }
}

final class ExtensionHealthTests: XCTestCase {
    func testMissingAfterThresholdThenOK() {
        var h = ExtensionHealth()
        XCTAssertNil(h.update(chromeWatched: true, lastFocusedReport: nil, now: t0, threshold: 20))
        XCTAssertNil(h.update(chromeWatched: true, lastFocusedReport: nil, now: t0 + 19, threshold: 20))
        XCTAssertEqual(
            h.update(chromeWatched: true, lastFocusedReport: nil, now: t0 + 20, threshold: 20), .missing(since: t0))
        XCTAssertTrue(h.isMissing)
        XCTAssertNil(h.update(chromeWatched: false, lastFocusedReport: nil, now: t0 + 30, threshold: 20))
        XCTAssertTrue(h.isMissing, "stays missing while Chrome is in the background")
        XCTAssertEqual(h.update(chromeWatched: false, lastFocusedReport: t0 + 31, now: t0 + 31, threshold: 20), .ok)
        XCTAssertFalse(h.isMissing)
    }

    func testRecentReportKeepsOK() {
        var h = ExtensionHealth()
        _ = h.update(chromeWatched: true, lastFocusedReport: nil, now: t0, threshold: 20)
        XCTAssertNil(h.update(chromeWatched: true, lastFocusedReport: t0 + 15, now: t0 + 30, threshold: 20))
        XCTAssertEqual(
            h.update(chromeWatched: true, lastFocusedReport: t0 + 15, now: t0 + 35, threshold: 20),
            .missing(since: t0 + 15))
    }

    func testChromeInBackgroundResetsTimer() {
        var h = ExtensionHealth()
        _ = h.update(chromeWatched: true, lastFocusedReport: nil, now: t0, threshold: 20)
        _ = h.update(chromeWatched: false, lastFocusedReport: nil, now: t0 + 10, threshold: 20)
        XCTAssertNil(h.update(chromeWatched: true, lastFocusedReport: nil, now: t0 + 25, threshold: 20))
        XCTAssertNotNil(h.update(chromeWatched: true, lastFocusedReport: nil, now: t0 + 45, threshold: 20))
    }
}
