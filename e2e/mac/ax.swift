// Drives the dev Mac app UI through Accessibility (needs the terminal to be trusted).
// ax.swift pair <server> <code>  |  ax.swift press <title>  |  ax.swift dump  |  ax.swift front <pid>
import AppKit
import ApplicationServices

let bundleID = "io.github.tubededentifrice.ParentalControl.dev"

func attr(_ e: AXUIElement, _ name: String) -> AnyObject? {
    var v: AnyObject?
    return AXUIElementCopyAttributeValue(e, name as CFString, &v) == .success ? v : nil
}

func children(_ e: AXUIElement) -> [AXUIElement] { attr(e, kAXChildrenAttribute) as? [AXUIElement] ?? [] }

func walk(_ e: AXUIElement, depth: Int = 0, _ visit: (AXUIElement, Int) -> Void) {
    visit(e, depth)
    for c in children(e) { walk(c, depth: depth + 1, visit) }
}

func label(_ e: AXUIElement) -> String {
    [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXPlaceholderValueAttribute]
        .compactMap { attr(e, $0) as? String }.first { !$0.isEmpty } ?? ""
}

func fail(_ msg: String) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
    exit(1)
}

guard AXIsProcessTrusted() else { fail("terminal is not trusted for Accessibility") }
let args = CommandLine.arguments.dropFirst()

if args.first == "front", let pid = args.dropFirst().first.flatMap({ pid_t($0) }) {
    let r = AXUIElementSetAttributeValue(
        AXUIElementCreateApplication(pid), kAXFrontmostAttribute as CFString, kCFBooleanTrue)
    exit(r == .success ? 0 : 1)
}

guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).first else {
    fail("dev app not running")
}
let root = AXUIElementCreateApplication(app.processIdentifier)

func elements(role: String) -> [AXUIElement] {
    var out: [AXUIElement] = []
    for w in attr(root, kAXWindowsAttribute) as? [AXUIElement] ?? [] {
        walk(w) { e, _ in if attr(e, kAXRoleAttribute) as? String == role { out.append(e) } }
    }
    return out
}

/// Waits up to 10 s for a button with this title, then presses it.
func press(_ title: String) {
    for _ in 0..<50 {
        if let b = elements(role: kAXButtonRole).first(where: { label($0) == title }) {
            let r = AXUIElementPerformAction(b, kAXPressAction as CFString)
            if r == .success { return }
        }
        usleep(200_000)
    }
    fail("no button \(title)")
}

func setField(_ placeholder: String, _ value: String) {
    for _ in 0..<50 {
        if let f = elements(role: kAXTextFieldRole).first(where: {
            (attr($0, kAXPlaceholderValueAttribute) as? String) == placeholder
        }) {
            AXUIElementSetAttributeValue(f, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            AXUIElementSetAttributeValue(f, kAXValueAttribute as CFString, value as CFString)
            return
        }
        usleep(200_000)
    }
    fail("no field \(placeholder)")
}

switch args.first {
case "pair":
    let a = Array(args)
    guard a.count == 3 else { fail("usage: pair <server> <code>") }
    setField("Server address", a[1])
    setField("Device code", a[2])
    usleep(300_000)
    press("Pair")
case "press":
    press(args.dropFirst().joined(separator: " "))
case "dump":
    for w in attr(root, kAXWindowsAttribute) as? [AXUIElement] ?? [] {
        walk(w) { e, d in
            print(String(repeating: "  ", count: d) + "\(attr(e, kAXRoleAttribute) as? String ?? "?") \(label(e))")
        }
    }
default:
    fail("usage: pair <server> <code> | press <title> | dump | front <pid>")
}
