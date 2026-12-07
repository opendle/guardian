import AppKit
import Combine
import PCKit
import SwiftUI

enum MessagePhase: Equatable {
    case reading
    case replying
    case sending
    case sent
    case failed
}

@MainActor
final class MessageModel: ObservableObject {
    @Published var message: KidMessage?
    @Published var phase: MessagePhase = .reading
    @Published var reply = ""

    var onAcknowledge: ((String) -> Void)?
    var onReply: ((String, String) -> Void)?
    var onFocusRequested: (() -> Void)?
}

/// Compact floating card for a parent message. Anchors top-right below the menu bar,
/// floats above overlays, and takes keyboard focus only when the kid clicks Reply.
@MainActor
final class MessagePanelController {
    let model = MessageModel()
    private var panel: OverlayPanel?
    private var host: NSHostingView<MessagePanelHost>?
    private var targetScreen: NSScreen?
    private var cancellables: Set<AnyCancellable> = []
    private var screenObserver: NSObjectProtocol?

    /// One level above `OverlayController.level` so a parent note stays visible over a block screen.
    static let level = NSWindow.Level(rawValue: OverlayController.level.rawValue + 1)

    init() {
        model.onFocusRequested = { [weak self] in self?.makeKey() }
        Publishers.Merge3(
            model.$message.map { _ in () },
            model.$phase.map { _ in () },
            model.$reply.map { _ in () }
        )
        .sink { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.reposition(animated: true)
            }
        }
        .store(in: &cancellables)

        screenObserver = NotificationCenter.default.addObserver(
            forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.reposition(animated: false) }
        }
    }

    var isVisible: Bool { model.message != nil && panel != nil }

    func show(_ message: KidMessage, on screen: NSScreen?) {
        let isNew = model.message?.id != message.id
        model.message = message
        if isNew {
            model.phase = .reading
            model.reply = ""
        }
        targetScreen = screen ?? NSScreen.main ?? NSScreen.screens.first
        guard let screen = targetScreen else { return }

        if panel == nil {
            let view = MessagePanelHost(model: model)
            let h = NSHostingView(rootView: view)
            h.layoutSubtreeIfNeeded()
            let size = h.fittingSize
            let finalFrame = Self.frame(for: size, on: screen)
            var startFrame = finalFrame
            startFrame.origin.y += 10

            let p = OverlayPanel(
                contentRect: startFrame,
                styleMask: [.borderless, .nonactivatingPanel],
                backing: .buffered,
                defer: false)
            p.passthrough = false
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
            p.contentView = h
            p.alphaValue = 0
            p.orderFrontRegardless()

            panel = p
            host = h

            NSAnimationContext.runAnimationGroup { ctx in
                ctx.duration = 0.24
                ctx.timingFunction = CAMediaTimingFunction(name: .easeOut)
                p.animator().alphaValue = 1
                p.animator().setFrame(finalFrame, display: true)
            }
        } else {
            panel?.orderFrontRegardless()
            reposition(animated: true)
        }
    }

    func bringToFront() {
        guard let panel else { return }
        panel.orderFrontRegardless()
        reposition(animated: false)
    }

    func dismiss(messageID: String?) {
        if let messageID, model.message?.id != messageID { return }
        model.message = nil
        model.phase = .reading
        model.reply = ""
        guard let closing = panel else { return }
        panel = nil
        host = nil
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.2
            ctx.timingFunction = CAMediaTimingFunction(name: .easeIn)
            closing.animator().alphaValue = 0
        } completionHandler: {
            MainActor.assumeIsolated { closing.orderOut(nil) }
        }
    }

    private func makeKey() {
        panel?.makeKeyAndOrderFront(nil)
    }

    private func reposition(animated: Bool) {
        guard let panel, let host, model.message != nil else { return }
        let screen = targetScreen ?? NSScreen.main ?? NSScreen.screens.first
        guard let screen else { return }
        host.layoutSubtreeIfNeeded()
        let size = host.fittingSize
        let next = Self.frame(for: size, on: screen)
        guard
            abs(panel.frame.width - next.width) > 0.5
                || abs(panel.frame.height - next.height) > 0.5
                || abs(panel.frame.origin.x - next.origin.x) > 0.5
                || abs(panel.frame.origin.y - next.origin.y) > 0.5
        else { return }
        if animated {
            NSAnimationContext.runAnimationGroup { ctx in
                ctx.duration = 0.22
                ctx.timingFunction = CAMediaTimingFunction(name: .easeOut)
                panel.animator().setFrame(next, display: true)
            }
        } else {
            panel.setFrame(next, display: true)
        }
    }

    private static func frame(for size: CGSize, on screen: NSScreen) -> CGRect {
        let vf = screen.visibleFrame
        return CGRect(
            x: round(vf.maxX - size.width),
            y: round(vf.maxY - size.height),
            width: ceil(size.width),
            height: ceil(size.height))
    }
}

/// Padded transparent wrapper so the floating card's drop shadow never clips.
private struct MessagePanelHost: View {
    @ObservedObject var model: MessageModel

    var body: some View {
        Group {
            if let message = model.message {
                MessageCardView(model: model, message: message)
                    .padding(.top, 12)
                    .padding(.trailing, 18)
                    .padding(.leading, 26)
                    .padding(.bottom, 32)
            }
        }
        .environment(\.colorScheme, .dark)
    }
}

struct MessageCardView: View {
    @ObservedObject var model: MessageModel
    let message: KidMessage
    @FocusState private var fieldFocused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 10) {
                Image(systemName: "bubble.left.fill")
                    .font(.system(size: 12.5, weight: .bold))
                    .foregroundStyle(.white)
                    .frame(width: 28, height: 28)
                    .background(Theme.accent.gradient, in: Circle())
                Text(message.senderName)
                    .font(.rounded(15, .bold))
                    .foregroundStyle(.primary)
                    .lineLimit(1)
                Spacer(minLength: 0)
            }

            Text(message.body)
                .font(.rounded(15.5, .regular))
                .foregroundStyle(.primary)
                .lineSpacing(2.5)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)

            footer
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 16)
        .frame(width: 360, alignment: .leading)
        .background {
            RoundedRectangle(cornerRadius: 22, style: .continuous)
                .fill(.regularMaterial)
                .overlay(
                    RoundedRectangle(cornerRadius: 22, style: .continuous)
                        .strokeBorder(.white.opacity(0.14), lineWidth: 1)
                )
                .shadow(color: .black.opacity(0.32), radius: 22, y: 10)
        }
        .animation(.spring(response: 0.32, dampingFraction: 0.86), value: model.phase)
    }

    @ViewBuilder private var footer: some View {
        switch model.phase {
        case .reading:
            HStack(spacing: 10) {
                Button("Got it") { model.onAcknowledge?(message.id) }
                    .buttonStyle(CompactPillStyle(kind: .secondary))
                Button("Reply") {
                    model.phase = .replying
                    model.onFocusRequested?()
                }
                .buttonStyle(CompactPillStyle(kind: .primary))
            }
            .padding(.top, 2)

        case .replying, .sending:
            VStack(spacing: 10) {
                TextField("Reply", text: $model.reply, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(.rounded(14.5))
                    .lineLimit(1...4)
                    .padding(.horizontal, 13)
                    .padding(.vertical, 10)
                    .background(
                        RoundedRectangle(cornerRadius: 13, style: .continuous)
                            .fill(.white.opacity(0.09))
                            .overlay(
                                RoundedRectangle(cornerRadius: 13, style: .continuous)
                                    .strokeBorder(
                                        fieldFocused ? Theme.accent.opacity(0.85) : .white.opacity(0.14),
                                        lineWidth: 1)
                            )
                    )
                    .focused($fieldFocused)
                    .onAppear {
                        model.onFocusRequested?()
                        fieldFocused = true
                    }
                    .onChange(of: model.reply) { _, v in
                        if v.count > 500 { model.reply = String(v.prefix(500)) }
                    }
                    .onSubmit(send)
                    .onKeyPress(.escape) {
                        guard model.phase == .replying else { return .ignored }
                        model.phase = .reading
                        return .handled
                    }
                    .disabled(model.phase == .sending)

                HStack(spacing: 10) {
                    Button("Cancel") { model.phase = .reading }
                        .buttonStyle(CompactPillStyle(kind: .secondary))
                        .disabled(model.phase == .sending)
                    Button(action: send) {
                        if model.phase == .sending {
                            ProgressView().controlSize(.small)
                        } else {
                            Text("Send")
                        }
                    }
                    .buttonStyle(CompactPillStyle(kind: .primary))
                    .disabled(model.phase == .sending || trimmedReply.isEmpty)
                }
            }
            .padding(.top, 2)

        case .failed:
            VStack(spacing: 10) {
                HStack(spacing: 8) {
                    Image(systemName: "wifi.exclamationmark")
                        .foregroundStyle(Theme.warm)
                    Text("Could not send")
                        .font(.rounded(13.5, .semibold))
                        .foregroundStyle(.primary)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 8)
                .background(.white.opacity(0.08), in: Capsule())

                HStack(spacing: 10) {
                    Button("Cancel") { model.phase = .reading }
                        .buttonStyle(CompactPillStyle(kind: .secondary))
                    Button("Try again", action: send)
                        .buttonStyle(CompactPillStyle(kind: .primary))
                }
            }
            .padding(.top, 2)

        case .sent:
            HStack(spacing: 8) {
                Image(systemName: "checkmark.circle.fill")
                    .foregroundStyle(Theme.calm)
                Text("Reply sent")
                    .font(.rounded(14, .semibold))
                    .foregroundStyle(.primary)
            }
            .frame(maxWidth: .infinity)
            .frame(height: 38)
            .background(.white.opacity(0.08), in: Capsule())
            .padding(.top, 2)
        }
    }

    private var trimmedReply: String {
        model.reply.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func send() {
        let text = trimmedReply
        guard !text.isEmpty, model.phase != .sending else { return }
        model.onReply?(message.id, text)
    }
}

private struct CompactPillStyle: ButtonStyle {
    enum Kind { case primary, secondary }
    let kind: Kind

    func makeBody(configuration: Configuration) -> some View {
        BodyView(configuration: configuration, kind: kind)
    }

    private struct BodyView: View {
        let configuration: Configuration
        let kind: Kind
        @Environment(\.isEnabled) private var enabled
        @State private var hover = false

        var body: some View {
            configuration.label
                .font(.rounded(14, .semibold))
                .lineLimit(1)
                .frame(maxWidth: .infinity, minHeight: 38)
                .foregroundStyle(kind == .primary ? Color.white : Color.primary)
                .background(
                    kind == .primary ? AnyShapeStyle(Theme.accent.gradient) : AnyShapeStyle(.white.opacity(0.12)),
                    in: Capsule()
                )
                .contentShape(Capsule())
                .scaleEffect(configuration.isPressed ? 0.97 : 1)
                .brightness(hover && enabled ? 0.04 : 0)
                .opacity(enabled ? 1 : 0.45)
                .animation(.spring(response: 0.22, dampingFraction: 0.8), value: configuration.isPressed)
                .onHover { hover = $0 }
        }
    }
}
