import AppKit
import PCKit
import SwiftUI

/// Borderless panel that takes keyboard focus without activating the app, so the covered app
/// stays frontmost (tracking keeps working) but gets no input.
final class OverlayPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

/// Shows `OverlayModel` on every screen, above the menu bar and the Dock.
@MainActor
final class OverlayController {
    let model = OverlayModel()
    private var panels: [OverlayPanel] = []
    private var cardScreen: NSScreen?
    private var observer: NSObjectProtocol?

    /// Above the Dock (20) and the menu bar (24), below pop-up menus and the screen saver.
    static let level = NSWindow.Level(rawValue: NSWindow.Level.mainMenu.rawValue + 2)

    init() {
        observer = NotificationCenter.default.addObserver(
            forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self, self.isVisible else { return }
                self.rebuild()
            }
        }
    }

    var isVisible: Bool { model.content != nil }

    func show(_ content: OverlayContent, on screen: NSScreen?) {
        if model.content == nil { Log.info("overlay: show") }
        let screen = screen ?? NSScreen.main ?? NSScreen.screens.first
        if case .block(let t, _, _) = content, case .block(let old, _, _)? = model.content, old.key != t.key {
            model.message = ""
        }
        if model.content == nil || screen != cardScreen || panels.isEmpty {
            cardScreen = screen
            if model.content == nil { model.message = "" }
            model.content = content
            rebuild()
        } else {
            model.content = content
        }
        panels.first { $0.screen == cardScreen }?.makeKeyAndOrderFront(nil)
    }

    func hide() {
        guard isVisible else { return }
        Log.info("overlay: hide")
        model.content = nil
        let closing = panels
        panels = []
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.18
            for p in closing { p.animator().alphaValue = 0 }
        } completionHandler: {
            MainActor.assumeIsolated { for p in closing { p.orderOut(nil) } }
        }
    }

    private func rebuild() {
        for p in panels { p.orderOut(nil) }
        panels = NSScreen.screens.map { screen in
            let p = OverlayPanel(
                contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered,
                defer: false)
            p.isFloatingPanel = true  // Sets the level to .floating: set the level after it.
            p.level = Self.level
            p.hidesOnDeactivate = false
            p.isOpaque = false
            p.backgroundColor = .clear
            p.hasShadow = false
            p.isMovable = false
            p.isReleasedWhenClosed = false
            p.animationBehavior = .none
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
            p.contentView = NSHostingView(rootView: OverlayRoot(model: model, showsCard: screen == cardScreen))
            p.setFrame(screen.frame, display: false)
            p.alphaValue = 0
            p.orderFrontRegardless()
            NSAnimationContext.runAnimationGroup { ctx in
                ctx.duration = 0.2
                p.animator().alphaValue = 1
            }
            return p
        }
    }
}
