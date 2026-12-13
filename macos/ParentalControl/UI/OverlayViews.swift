import AppKit
import Combine
import PCKit
import SwiftUI

enum RequestPhase: Equatable {
    case idle
    case composing
    case sending
    case waiting
    case approved
    case denied
    case expired
    case failed
}

struct TargetInfo: Equatable {
    var key: String
    var name: String
    var icon: NSImage?
}

enum OverlayContent: Equatable {
    case block(TargetInfo, reason: String?, request: RequestPhase)
    case challenge(TargetInfo, reason: String?, request: RequestPhase)
    case extensionMissing(icon: NSImage?)

    var subjectKey: String? {
        switch self {
        case .block(let info, _, _), .challenge(let info, _, _): info.key
        case .extensionMissing: nil
        }
    }

    var tint: Color {
        switch self {
        case .block: Color(red: 0.74, green: 0.27, blue: 0.15)
        case .challenge: Color(red: 0.13, green: 0.39, blue: 0.78)
        case .extensionMissing: Theme.accent
        }
    }
}

@MainActor
final class OverlayModel: ObservableObject {
    @Published var content: OverlayContent?
    @Published var message = ""

    var onAsk: ((String?) -> Void)?
    var onCompose: (() -> Void)?
    var onCancel: (() -> Void)?
    var onGoBack: (() -> Void)?
    var onContinue: (() -> Void)?
    var onOpenExtensions: (() -> Void)?
}

/// Full-screen overlay. Only the panel on the target screen shows the card.
struct OverlayRoot: View {
    @ObservedObject var model: OverlayModel
    let showsCard: Bool
    /// Offscreen rendering cannot capture the behind-window blur: draw sample content instead.
    var snapshot = false

    var body: some View {
        ZStack {
            if snapshot { SampleContent() }
            backdrop
            if showsCard, let content = model.content {
                foreground(content)
                    .transition(.asymmetric(insertion: .scale(scale: 0.96).combined(with: .opacity), removal: .opacity))
            }
        }
        .animation(.spring(response: 0.42, dampingFraction: 0.86), value: model.content)
        .environment(\.colorScheme, .dark)
        .ignoresSafeArea()
    }

    @ViewBuilder private var backdrop: some View {
        if let content = model.content {
            ZStack {
                if snapshot {
                    Rectangle().fill(.black.opacity(0.35))
                } else {
                    VisualEffect(material: .fullScreenUI)
                }
                LinearGradient(
                    colors: [content.tint.opacity(0.42), Color.black.opacity(0.7)],
                    startPoint: .top, endPoint: .bottom)
            }
            .transition(.opacity)
        } else {
            Color.clear
        }
    }

    @ViewBuilder private func foreground(_ content: OverlayContent) -> some View {
        switch content {
        case .block(let t, let reason, let request):
            Card {
                BadgedIcon(icon: t.icon, symbol: "lock.fill", tint: content.tint)
                Headline(title: "\(t.name) is blocked", detail: reason)
                AccessActions(model: model, phase: request, challenge: false, tint: content.tint)
            }
        case .challenge(let t, let reason, let request):
            Card {
                BadgedIcon(icon: t.icon, symbol: "hand.raised.fill", tint: content.tint)
                Headline(title: "Open \(t.name)?", detail: reason)
                AccessActions(model: model, phase: request, challenge: true, tint: content.tint)
            }
        case .extensionMissing(let icon):
            Card {
                BadgedIcon(icon: icon, symbol: "puzzlepiece.extension.fill", tint: Theme.warm)
                Headline(title: "Chrome extension is off", detail: nil)
                Button("Open Extensions") { model.onOpenExtensions?() }
                    .buttonStyle(PillButtonStyle(kind: .primary, minWidth: 180))
                    .keyboardShortcut(.defaultAction)
                    .padding(.top, 6)
            }
        }
    }
}

/// Stand-in for the covered app in snapshots.
private struct SampleContent: View {
    var body: some View {
        ZStack {
            LinearGradient(
                colors: [Color(red: 0.55, green: 0.62, blue: 0.75), Color(red: 0.82, green: 0.74, blue: 0.66)],
                startPoint: .topLeading, endPoint: .bottomTrailing)
            VStack(alignment: .leading, spacing: 14) {
                ForEach(0..<9) { i in
                    RoundedRectangle(cornerRadius: 6).fill(.white.opacity(0.5))
                        .frame(width: CGFloat(300 + (i * 97) % 500), height: 14)
                }
            }
            .blur(radius: 18)
        }
    }
}

private struct Card<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        VStack(spacing: 22) { content }
            .padding(.horizontal, 44)
            .padding(.top, 44)
            .padding(.bottom, 36)
            .frame(width: 460)
            .background {
                RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous)
                    .fill(.regularMaterial)
                    .overlay(
                        RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous)
                            .strokeBorder(.white.opacity(0.1), lineWidth: 1)
                    )
                    .shadow(color: .black.opacity(0.35), radius: 40, y: 16)
            }
    }
}

private struct Headline: View {
    let title: String
    let detail: String?

    var body: some View {
        VStack(spacing: 10) {
            Text(title)
                .font(.rounded(26, .bold))
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            if let detail, !detail.isEmpty {
                Text(detail)
                    .font(.rounded(16))
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .lineSpacing(2)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

private struct AccessActions: View {
    @ObservedObject var model: OverlayModel
    let phase: RequestPhase
    let challenge: Bool
    let tint: Color
    @FocusState private var fieldFocused: Bool

    var body: some View {
        VStack(spacing: 14) {
            switch phase {
            case .idle:
                if challenge {
                    Label("If you continue, Guardian will tell your parents.", systemImage: "bell.fill")
                        .font(.rounded(13, .medium))
                        .foregroundStyle(.secondary)
                    challengeButtons
                    Button("Ask a parent") { model.onCompose?() }.buttonStyle(PillButtonStyle(kind: .quiet))
                } else {
                    buttons(primary: "Ask a parent") { model.onCompose?() }
                }
            case .composing, .sending:
                TextField("Add a message", text: $model.message, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(.rounded(15))
                    .lineLimit(1...4)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 12)
                    .background(.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                    .focused($fieldFocused)
                    .onAppear { fieldFocused = true }
                    .onChange(of: model.message) { _, v in if v.count > 300 { model.message = String(v.prefix(300)) } }
                    .onSubmit(send)
                    .disabled(phase == .sending)
                HStack(spacing: 12) {
                    Button("Cancel") { model.onCancel?() }
                        .buttonStyle(PillButtonStyle(kind: .secondary))
                        .keyboardShortcut(.cancelAction)
                        .disabled(phase == .sending)
                    Button(action: send) {
                        if phase == .sending { ProgressView().controlSize(.small) } else { Text("Send") }
                    }
                    .buttonStyle(PillButtonStyle(kind: .primary, tint: tint))
                    .keyboardShortcut(.defaultAction)
                    .disabled(phase == .sending)
                }
            case .waiting:
                Status(symbol: nil, text: "Waiting for a parent", tint: tint, pulsing: true)
                if challenge {
                    challengeButtons
                } else {
                    Button("Go back") { model.onGoBack?() }.buttonStyle(PillButtonStyle(kind: .secondary))
                }
            case .approved:
                Status(symbol: "checkmark.circle.fill", text: "Approved", tint: Theme.calm, pulsing: false)
            case .denied:
                Status(symbol: "xmark.circle.fill", text: "A parent said no", tint: Theme.warm, pulsing: false)
                Button("Go back") { model.onGoBack?() }
                    .buttonStyle(PillButtonStyle(kind: .primary, tint: tint))
                    .keyboardShortcut(.defaultAction)
            case .expired:
                Status(symbol: "clock.fill", text: "No answer yet", tint: .secondary, pulsing: false)
                buttons(primary: "Ask again") { model.onCompose?() }
            case .failed:
                Status(symbol: "wifi.exclamationmark", text: "Could not send", tint: Theme.warm, pulsing: false)
                buttons(primary: "Try again") { send() }
            }
        }
        .padding(.top, 6)
        .animation(.spring(response: 0.35, dampingFraction: 0.85), value: phase)
    }

    private var challengeButtons: some View {
        HStack(spacing: 12) {
            Button("Continue") { model.onContinue?() }.buttonStyle(PillButtonStyle(kind: .secondary))
            Button("Go back") { model.onGoBack?() }
                .buttonStyle(PillButtonStyle(kind: .primary, tint: tint))
                .keyboardShortcut(.defaultAction)
        }
    }

    private func send() {
        let m = model.message.trimmingCharacters(in: .whitespacesAndNewlines)
        model.onAsk?(m.isEmpty ? nil : m)
    }

    private func buttons(primary: String, action: @escaping () -> Void) -> some View {
        HStack(spacing: 12) {
            Button("Go back") { model.onGoBack?() }.buttonStyle(PillButtonStyle(kind: .secondary))
            Button(primary, action: action)
                .buttonStyle(PillButtonStyle(kind: .primary, tint: tint))
                .keyboardShortcut(.defaultAction)
        }
    }
}

private struct Status: View {
    let symbol: String?
    let text: String
    let tint: Color
    let pulsing: Bool
    @State private var pulse = false

    var body: some View {
        HStack(spacing: 10) {
            if let symbol {
                Image(systemName: symbol).foregroundStyle(tint)
            } else {
                Circle()
                    .fill(tint)
                    .frame(width: 9, height: 9)
                    .scaleEffect(pulse ? 1 : 0.6)
                    .opacity(pulse ? 1 : 0.5)
                    .animation(pulsing ? .easeInOut(duration: 0.9).repeatForever() : .default, value: pulse)
                    .onAppear { pulse = pulsing }
            }
            Text(text)
        }
        .font(.rounded(16, .semibold))
        .padding(.horizontal, 20)
        .frame(minHeight: 44)
        .background(.white.opacity(0.08), in: Capsule())
    }
}
