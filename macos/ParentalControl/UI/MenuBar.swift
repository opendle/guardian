import AppKit
import PCKit

/// Menu-bar item. No Quit item: Option shows a hidden Quit in place of the last item.
@MainActor
final class MenuBar: NSObject, NSMenuDelegate {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let menu = NSMenu()
    private unowned let app: AppController

    init(app: AppController) {
        self.app = app
        super.init()
        menu.delegate = self
        menu.autoenablesItems = false
        item.menu = menu
        refresh()
    }

    func refresh() {
        let symbol: String
        switch app.health {
        case .unpaired: symbol = "shield.slash"
        case .ok: symbol = "checkmark.shield"
        case .warning: symbol = "exclamationmark.shield"
        case .unlocked: symbol = "lock.open"
        }
        let image = NSImage(
            systemSymbolName: symbol,
            accessibilityDescription: AppEnvironment.current.isDev ? "Guardian Dev" : "Guardian")
        image?.isTemplate = true
        item.button?.image = image
    }

    func open() { item.button?.performClick(nil) }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        menu.addItem(header())
        menu.addItem(.separator())
        if app.isPaired {
            if let msg = app.agent.activeMessage {
                add("Message from \(msg.senderName)") { $0.agent.showActiveMessage() }
                menu.addItem(.separator())
            }
            if app.agent.isUnlocked {
                add("Lock Now") { $0.agent.lockNow() }
            } else {
                add("Unlock This Mac…") { $0.showUnlock() }
            }
            menu.addItem(.separator())
            add("Chrome Extension…") { $0.showChromeSetup() }
            let showFolder = add("Show Extension Folder") { $0.revealExtensionFolder() }
            showFolder.isAlternate = true
            showFolder.keyEquivalentModifierMask = .option
            if !app.agent.monitor.accessibilityTrusted {
                add("Allow Window Titles…") { $0.agent.monitor.requestAccessibility() }
            }
            if app.canCheckForUpdates {
                add("Check for Updates…") { $0.checkForUpdates() }
            }
            addVersionItems()
            menu.addItem(.separator())
            add("Unpair…") { $0.showUnpair() }
        } else {
            if app.canCheckForUpdates {
                add("Check for Updates…") { $0.checkForUpdates() }
            }
            addVersionItems()
            menu.addItem(.separator())
            add("Pair This Mac…") { $0.showPairing() }
        }
        let quit = add("Quit") { _ in NSApp.terminate(nil) }
        quit.isAlternate = true
        quit.keyEquivalentModifierMask = .option
    }

    private func addVersionItems() {
        add("Version \(app.env.clientVersion)") { $0.showAbout() }
        let copy = add("Copy Version") { $0.copyVersion() }
        copy.isAlternate = true
        copy.keyEquivalentModifierMask = .option
    }

    private func header() -> NSMenuItem {
        let title: String
        let color: NSColor
        switch app.health {
        case .unpaired:
            title = "Not Paired"
            color = .systemGray
        case .ok:
            title = app.agent.pairing?.kidName ?? ""
            color = .systemGreen
        case .warning(let text):
            title = "\(app.agent.pairing?.kidName ?? "") · \(text)"
            color = .systemOrange
        case .unlocked(let until):
            title = "Unlocked until \(until.formatted(date: .omitted, time: .shortened))"
            color = .systemOrange
        }
        let i = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        i.isEnabled = false
        i.attributedTitle = NSAttributedString(
            string: title,
            attributes: [.font: NSFont.systemFont(ofSize: 13, weight: .semibold), .foregroundColor: NSColor.labelColor])
        i.image = Self.dot(color)
        return i
    }

    private static func dot(_ color: NSColor) -> NSImage {
        NSImage(size: NSSize(width: 10, height: 10), flipped: false) { r in
            color.setFill()
            NSBezierPath(ovalIn: r.insetBy(dx: 1, dy: 1)).fill()
            return true
        }
    }

    @discardableResult
    private func add(_ title: String, _ action: @escaping @MainActor (AppController) -> Void) -> NSMenuItem {
        let i = ClosureMenuItem(title: title) { [weak self] in
            if let self { action(self.app) }
        }
        menu.addItem(i)
        return i
    }
}

@MainActor
final class ClosureMenuItem: NSMenuItem {
    private let handler: @MainActor () -> Void

    init(title: String, handler: @escaping @MainActor () -> Void) {
        self.handler = handler
        super.init(title: title, action: #selector(run), keyEquivalent: "")
        target = self
    }

    required init(coder: NSCoder) { fatalError() }

    @objc private func run() { handler() }
}
