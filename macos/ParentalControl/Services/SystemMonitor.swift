import AppKit
import ApplicationServices
import IOKit.pwr_mgt
import PCKit

/// Reads the Mac state: frontmost app, screen, input idle time, media assertions, windows.
@MainActor
final class SystemMonitor {
    var onChange: (() -> Void)?
    var onSleep: (() -> Void)?
    var onWake: (() -> Void)?
    var onPowerOff: (() -> Void)?

    private(set) var systemAsleep = false
    private var screensaverRunning = false
    private var displaysAsleep = false
    private var tokens: [NSObjectProtocol] = []

    init() {
        let ws = NSWorkspace.shared.notificationCenter
        func on(_ c: NotificationCenter, _ name: Notification.Name, _ f: @escaping @MainActor () -> Void) {
            tokens.append(
                c.addObserver(forName: name, object: nil, queue: .main) { _ in MainActor.assumeIsolated { f() } })
        }
        on(ws, NSWorkspace.didActivateApplicationNotification) { [weak self] in self?.onChange?() }
        on(ws, NSWorkspace.sessionDidBecomeActiveNotification) { [weak self] in self?.onChange?() }
        on(ws, NSWorkspace.sessionDidResignActiveNotification) { [weak self] in self?.onChange?() }
        on(ws, NSWorkspace.screensDidSleepNotification) { [weak self] in
            self?.displaysAsleep = true
            self?.onChange?()
        }
        on(ws, NSWorkspace.screensDidWakeNotification) { [weak self] in
            self?.displaysAsleep = false
            self?.onChange?()
        }
        on(ws, NSWorkspace.willSleepNotification) { [weak self] in
            self?.systemAsleep = true
            self?.onSleep?()
        }
        on(ws, NSWorkspace.didWakeNotification) { [weak self] in
            self?.systemAsleep = false
            self?.onWake?()
        }
        on(ws, NSWorkspace.willPowerOffNotification) { [weak self] in self?.onPowerOff?() }
        let dist = DistributedNotificationCenter.default()
        on(dist, .init("com.apple.screenIsLocked")) { [weak self] in self?.onChange?() }
        on(dist, .init("com.apple.screenIsUnlocked")) { [weak self] in self?.onChange?() }
        on(dist, .init("com.apple.screensaver.didstart")) { [weak self] in
            self?.screensaverRunning = true
            self?.onChange?()
        }
        on(dist, .init("com.apple.screensaver.didstop")) { [weak self] in
            self?.screensaverRunning = false
            self?.onChange?()
        }
    }

    var frontmost: NSRunningApplication? {
        #if DEBUG
            if let id = Self.devFrontmost,
                let app = NSRunningApplication.runningApplications(withBundleIdentifier: id).first(where: {
                    !$0.isTerminated
                })
            {
                return app
            }
        #endif
        return NSWorkspace.shared.frontmostApplication
    }

    #if DEBUG
        /// Dev only: while an app with this bundle ID runs, it counts as frontmost. The full-stack e2e test
        /// uses it with headless Chrome for Testing, so on-screen time does not depend on the developer's focus.
        private static let devFrontmost = ProcessInfo.processInfo.environment["PC_DEV_FRONTMOST"]
    #endif

    var screen: ScreenState {
        if systemAsleep || displaysAsleep || CGDisplayIsAsleep(CGMainDisplayID()) != 0 { return .asleep }
        let session = CGSessionCopyCurrentDictionary() as? [String: Any] ?? [:]
        let locked = session["CGSSessionScreenIsLocked"] as? Bool ?? false
        let onConsole = session[kCGSessionOnConsoleKey as String] as? Bool ?? true
        if locked || !onConsole || screensaverRunning || frontmost?.bundleIdentifier == "com.apple.ScreenSaver.Engine" {
            return .locked
        }
        return .active
    }

    var secondsSinceInput: TimeInterval {
        CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: CGEventType(rawValue: ~0)!)
    }

    /// The app keeps the display awake (video playback).
    func holdsDisplayAssertion(pid: pid_t) -> Bool {
        var unmanaged: Unmanaged<CFDictionary>?
        guard IOPMCopyAssertionsByProcess(&unmanaged) == kIOReturnSuccess,
            let dict = unmanaged?.takeRetainedValue() as? [NSNumber: [[String: Any]]]
        else { return false }
        let types: Set<String> = ["PreventUserIdleDisplaySleep", "NoDisplaySleepAssertion"]
        return dict[NSNumber(value: pid)]?.contains { types.contains($0["AssertType"] as? String ?? "") } ?? false
    }

    var accessibilityTrusted: Bool { AXIsProcessTrusted() }

    func requestAccessibility() {
        // Value of kAXTrustedCheckOptionPrompt (a C global that Swift 6 rejects).
        _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
    }

    /// Focused window title. Needs Accessibility; nil without it.
    func windowTitle(pid: pid_t) -> String? {
        guard AXIsProcessTrusted() else { return nil }
        let app = AXUIElementCreateApplication(pid)
        var window: CFTypeRef?
        guard AXUIElementCopyAttributeValue(app, kAXFocusedWindowAttribute as CFString, &window) == .success,
            let window, CFGetTypeID(window) == AXUIElementGetTypeID()
        else { return nil }
        var title: CFTypeRef?
        guard AXUIElementCopyAttributeValue(window as! AXUIElement, kAXTitleAttribute as CFString, &title) == .success
        else { return nil }
        return title as? String
    }

    /// Bounds of the app's normal on-screen windows (no Screen Recording permission needed).
    func windowFrames(pid: pid_t) -> [CGRect] {
        guard
            let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
                as? [[String: Any]]
        else { return [] }
        return list.compactMap { w in
            guard (w[kCGWindowOwnerPID as String] as? pid_t) == pid, (w[kCGWindowLayer as String] as? Int) == 0,
                let b = w[kCGWindowBounds as String] as? NSDictionary, let r = CGRect(dictionaryRepresentation: b),
                r.width > 50, r.height > 50
            else { return nil }
            return r
        }
    }

    /// Screen that shows most of the app's front window.
    func screen(for pid: pid_t) -> NSScreen? {
        guard let front = windowFrames(pid: pid).first, let primary = NSScreen.screens.first else { return nil }
        // CG window coordinates have the origin at the top left of the primary screen.
        let flipped = CGRect(
            x: front.minX, y: primary.frame.maxY - front.maxY, width: front.width, height: front.height)
        return NSScreen.screens.max {
            $0.frame.intersection(flipped).width * $0.frame.intersection(flipped).height
                < $1.frame.intersection(flipped).width * $1.frame.intersection(flipped).height
        }
    }

    static var bootTime: Date {
        var tv = timeval()
        var size = MemoryLayout<timeval>.size
        var mib: [Int32] = [CTL_KERN, KERN_BOOTTIME]
        guard sysctl(&mib, 2, &tv, &size, nil, 0) == 0 else { return Date() }
        return Date(timeIntervalSince1970: TimeInterval(tv.tv_sec) + TimeInterval(tv.tv_usec) / 1_000_000)
    }

    static var hardwareModel: String? {
        var size = 0
        sysctlbyname("hw.model", nil, &size, nil, 0)
        guard size > 0 else { return nil }
        var buf = [UInt8](repeating: 0, count: size)
        sysctlbyname("hw.model", &buf, &size, nil, 0)
        return String(decoding: buf.prefix { $0 != 0 }, as: UTF8.self)
    }

    static var osVersion: String {
        let v = ProcessInfo.processInfo.operatingSystemVersion
        return v.patchVersion > 0
            ? "\(v.majorVersion).\(v.minorVersion).\(v.patchVersion)" : "\(v.majorVersion).\(v.minorVersion)"
    }
}
