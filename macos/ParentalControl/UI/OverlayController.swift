import AppKit
import PCKit
import SwiftUI

/// Borderless panel that takes keyboard focus without activating the app, so the covered app
/// stays frontmost (tracking keeps working) but gets no input.
final class OverlayPanel: NSPanel {
    var passthrough = false
    override var canBecomeKey: Bool { !passthrough }
    override var canBecomeMain: Bool { false }
}

/// Small non-blocking corner toast for transparent AI allows.
private struct NoticeToast: View {
    let text: String

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: "checkmark.circle.fill")
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(Theme.calm)
            Text(text)
                .font(.rounded(13.5, .semibold))
                .foregroundStyle(.primary)
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .frame(maxWidth: 320, alignment: .leading)
        .background(.regularMaterial, in: Capsule())
        .overlay(Capsule().strokeBorder(.white.opacity(0.14), lineWidth: 1))
        .shadow(color: .black.opacity(0.28), radius: 18, y: 8)
        .environment(\.colorScheme, .dark)
    }
}

/// Shows `OverlayModel` on every screen, above the menu bar and the Dock.
@MainActor
final class OverlayController {
    let model = OverlayModel()
    private var panels: [OverlayPanel] = []
    private var cardScreen: NSScreen?
    private var observer: NSObjectProtocol?
    private var noticePanel: OverlayPanel?
    private var noticeTask: Task<Void, Never>?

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
        if !content.isPassthrough { hideNotice() }
        let old = model.content
        if old == nil { Log.info("overlay: show") }
        let screen = screen ?? NSScreen.main ?? NSScreen.screens.first
        if case .block(let t, _, _) = content, case .block(let prev, _, _)? = old, prev.key != t.key {
            model.message = ""
        }
        let modeChanged = old?.isPassthrough != content.isPassthrough
        if old == nil || screen != cardScreen || panels.isEmpty || modeChanged {
            cardScreen = screen
            if old == nil { model.message = "" }
            model.content = content
            rebuild()
        } else {
            model.content = content
        }
        if !content.isPassthrough {
            panels.first { $0.screen == cardScreen }?.makeKeyAndOrderFront(nil)
        }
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

    /// Shows a small click-through corner pill for 4.5 s (used when AI allows transparently).
    func showNotice(_ text: String, on screen: NSScreen?) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        hideNotice()
        guard let screen = screen ?? NSScreen.main ?? NSScreen.screens.first else { return }
        let host = NSHostingView(rootView: NoticeToast(text: trimmed))
        let size = host.fittingSize
        let origin = CGPoint(
            x: screen.visibleFrame.maxX - size.width - 18,
            y: screen.visibleFrame.maxY - size.height - 14)
        let p = OverlayPanel(
            contentRect: CGRect(origin: origin, size: size),
            styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        p.passthrough = true
        p.ignoresMouseEvents = true
        p.isFloatingPanel = true
        p.level = Self.level
        p.hidesOnDeactivate = false
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = false
        p.isMovable = false
        p.isReleasedWhenClosed = false
        p.animationBehavior = .none
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        p.contentView = host
        p.alphaValue = 0
        p.orderFrontRegardless()
        noticePanel = p
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.18
            p.animator().alphaValue = 1
        }
        noticeTask = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(4500))
            guard !Task.isCancelled else { return }
            self?.hideNotice()
        }
    }

    func hideNotice() {
        noticeTask?.cancel()
        noticeTask = nil
        guard let p = noticePanel else { return }
        noticePanel = nil
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.2
            p.animator().alphaValue = 0
        } completionHandler: {
            MainActor.assumeIsolated { p.orderOut(nil) }
        }
    }

    private func rebuild() {
        for p in panels { p.orderOut(nil) }
        let passthrough = model.content?.isPassthrough == true
        let targetScreens = passthrough ? [cardScreen].compactMap { $0 } : NSScreen.screens
        panels = targetScreens.map { screen in
            let p = OverlayPanel(
                contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered,
                defer: false)
            p.passthrough = passthrough
            p.ignoresMouseEvents = passthrough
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
