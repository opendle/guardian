import XCTest

@testable import PCKit

final class UnlockTests: XCTestCase {
    func testActiveWindow() {
        let t0 = Date(timeIntervalSince1970: 1_000_000)
        let u = UnlockState(startedAt: t0, minutes: 15)
        XCTAssertEqual(u.until, t0 + 900)
        XCTAssertTrue(u.isActive(now: t0))
        XCTAssertTrue(u.isActive(now: t0 + 899))
        XCTAssertFalse(u.isActive(now: t0 + 900))
        XCTAssertFalse(u.isActive(now: t0 - 3600), "clock set back")
    }

    func testCodeFormat() {
        XCTAssertEqual(String.normalizedUnlockCode(" 482-913 7"), "482913")
        XCTAssertEqual(String.displayUnlockCode("482913"), "482 913")
        XCTAssertEqual(String.displayUnlockCode("48"), "48")
    }
}
