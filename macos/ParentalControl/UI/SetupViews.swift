import AppKit
import PCKit
import SwiftUI

@MainActor
final class SetupModel: ObservableObject {
    enum Step { case pair, paired, chrome, unlock, unpair }
    enum ChromeInstallMode: Hashable { case profile, store }

    @Published var step: Step = .pair
    @Published var chromeInstallMode: ChromeInstallMode = .profile
    @Published var server = ""
    @Published var code = ""
    @Published var error: String?
    @Published var busy = false
    @Published var kidName = ""
    @Published var extensionConnected = false
    @Published var unlockCode = ""
    @Published var unlockRequest: RequestPhase = .idle
    @Published var unpairRequest: RequestPhase = .idle

    var onPair: ((URL, String) -> Void)?
    var onDownloadProfile: (() -> Void)?
    var onOpenDeviceManagement: (() -> Void)?
    var onOpenStore: (() -> Void)?
    var onDone: (() -> Void)?
    var onUnlock: ((String) -> Void)?
    var onRequestUnlock: (() -> Void)?
    var onRequestUnpair: (() -> Void)?

    var canUnlock: Bool { !busy && String.normalizedUnlockCode(unlockCode).count == 6 }

    func unlock() {
        guard canUnlock else { return }
        error = nil
        busy = true
        onUnlock?(String.normalizedUnlockCode(unlockCode))
    }

    var canPair: Bool {
        !busy && normalizedServerURL(server) != nil && String.normalizedPairingCode(code).count == 8
    }

    func pair() {
        guard canPair, let url = normalizedServerURL(server) else { return }
        error = nil
        busy = true
        onPair?(url, String.normalizedPairingCode(code))
    }
}

struct SetupRoot: View {
    @ObservedObject var model: SetupModel

    var body: some View {
        Group {
            switch model.step {
            case .pair: PairView(model: model)
            case .paired: PairedView(model: model)
            case .chrome: ChromeView(model: model)
            case .unlock: UnlockView(model: model)
            case .unpair: UnpairView(model: model)
            }
        }
        .frame(width: 450)
        .padding(.top, 8)
        .animation(.spring(response: 0.4, dampingFraction: 0.9), value: model.step)
    }
}

private struct Hero: View {
    let symbol: String
    let tint: Color
    let title: String

    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: symbol)
                .font(.system(size: 30, weight: .semibold))
                .foregroundStyle(.white)
                .frame(width: 64, height: 64)
                .background(tint.gradient, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
                .shadow(color: tint.opacity(0.35), radius: 10, y: 4)
            Text(title).font(.rounded(22, .bold))
        }
    }
}

private struct PairView: View {
    @ObservedObject var model: SetupModel
    @FocusState private var focus: Field?
    enum Field { case server, code }

    var body: some View {
        VStack(spacing: 26) {
            Hero(symbol: "lock.shield.fill", tint: Theme.accent, title: "Pair This Mac")
            VStack(spacing: 10) {
                InputField(placeholder: "Server address", text: $model.server)
                    .focused($focus, equals: .server)
                    .onSubmit { focus = .code }
                InputField(placeholder: "Device code", text: $model.code, monospaced: true)
                    .focused($focus, equals: .code)
                    .onChange(of: model.code) { _, v in
                        let f = String.displayPairingCode(v)
                        if f != v { model.code = f }
                    }
                    .onSubmit { model.pair() }
                if let error = model.error {
                    Text(error)
                        .font(.rounded(13, .medium))
                        .foregroundStyle(.red)
                        .multilineTextAlignment(.center)
                        .transition(.opacity)
                }
            }
            Button(action: model.pair) {
                if model.busy { ProgressView().controlSize(.small) } else { Text("Pair") }
            }
            .buttonStyle(PillButtonStyle(kind: .primary, minWidth: 160))
            .keyboardShortcut(.defaultAction)
            .disabled(!model.canPair)
        }
        .padding(36)
        .onAppear { focus = model.server.isEmpty ? .server : .code }
    }
}

private struct UnlockView: View {
    @ObservedObject var model: SetupModel
    @FocusState private var focused: Bool

    var body: some View {
        VStack(spacing: 24) {
            Hero(symbol: "lock.open.fill", tint: .orange, title: "Unlock This Mac")
            VStack(spacing: 10) {
                InputField(placeholder: "Unlock code", text: $model.unlockCode, monospaced: true)
                    .focused($focused)
                    .onChange(of: model.unlockCode) { _, v in
                        let f = String.displayUnlockCode(v)
                        if f != v { model.unlockCode = f }
                    }
                    .onSubmit { model.unlock() }
                if let error = model.error {
                    Text(error)
                        .font(.rounded(13, .medium))
                        .foregroundStyle(.red)
                        .multilineTextAlignment(.center)
                        .transition(.opacity)
                }
            }
            HStack(spacing: 12) {
                if model.unlockRequest == .idle {
                    Button("Ask a parent") { model.onRequestUnlock?() }
                        .buttonStyle(PillButtonStyle(kind: .secondary, minWidth: 140))
                        .disabled(model.busy)
                }
                Button(action: model.unlock) {
                    if model.busy { ProgressView().controlSize(.small) } else { Text("Unlock") }
                }
                .buttonStyle(PillButtonStyle(kind: .primary, minWidth: 140))
                .keyboardShortcut(.defaultAction)
                .disabled(!model.canUnlock)
            }
            if model.unlockRequest != .idle {
                RequestStatusPill(phase: model.unlockRequest) { model.onRequestUnlock?() }
            }
        }
        .padding(36)
        .animation(.spring(response: 0.35, dampingFraction: 0.85), value: model.unlockRequest)
        .onAppear { focused = true }
    }
}

private struct UnpairView: View {
    @ObservedObject var model: SetupModel

    var body: some View {
        VStack(spacing: 24) {
            Hero(symbol: "shield.slash.fill", tint: Theme.warm, title: "Unpair This Mac")
            if model.unpairRequest == .idle {
                Button("Ask a parent") { model.onRequestUnpair?() }
                    .buttonStyle(PillButtonStyle(kind: .primary, minWidth: 160))
                    .keyboardShortcut(.defaultAction)
            } else {
                RequestStatusPill(phase: model.unpairRequest) { model.onRequestUnpair?() }
            }
        }
        .padding(36)
        .animation(.spring(response: 0.35, dampingFraction: 0.85), value: model.unpairRequest)
    }
}

private struct RequestStatusPill: View {
    let phase: RequestPhase
    let onRetry: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            switch phase {
            case .sending, .waiting:
                ProgressView().controlSize(.small)
                Text(phase == .sending ? "Sending…" : "Waiting for a parent")
            case .approved:
                Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.calm)
                Text("Approved")
            case .denied:
                Image(systemName: "xmark.circle.fill").foregroundStyle(Theme.warm)
                Text("A parent said no")
            case .expired:
                Image(systemName: "clock.fill").foregroundStyle(.secondary)
                Text("No answer yet")
                Button("Ask again", action: onRetry).buttonStyle(.link)
            case .failed:
                Image(systemName: "wifi.exclamationmark").foregroundStyle(Theme.warm)
                Text("Could not send")
                Button("Try again", action: onRetry).buttonStyle(.link)
            case .idle, .composing:
                EmptyView()
            }
        }
        .font(.rounded(14, .semibold))
        .padding(.horizontal, 16)
        .frame(minHeight: 38)
        .background(.quaternary.opacity(0.5), in: Capsule())
    }
}

private struct InputField: View {
    let placeholder: String
    @Binding var text: String
    var monospaced = false

    var body: some View {
        TextField(placeholder, text: $text)
            .textFieldStyle(.plain)
            .font(monospaced ? .rounded(17, .semibold) : .rounded(15))
            .tracking(monospaced && !text.isEmpty ? 2 : 0)
            .multilineTextAlignment(.center)
            .autocorrectionDisabled()
            .padding(.vertical, 12)
            .padding(.horizontal, 14)
            .background(.quaternary.opacity(0.6), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}

private struct PairedView: View {
    @ObservedObject var model: SetupModel

    var body: some View {
        VStack(spacing: 26) {
            Hero(symbol: "checkmark", tint: Theme.calm, title: "Paired with \(model.kidName)")
            Button("Continue") { model.step = .chrome }
                .buttonStyle(PillButtonStyle(kind: .primary, minWidth: 160))
                .keyboardShortcut(.defaultAction)
        }
        .padding(36)
    }
}

private struct ChromeView: View {
    @ObservedObject var model: SetupModel

    var body: some View {
        VStack(spacing: 22) {
            Hero(symbol: "puzzlepiece.extension.fill", tint: Theme.warm, title: "Add the Chrome Extension")

            Picker("", selection: $model.chromeInstallMode) {
                Text("Chrome profile").tag(SetupModel.ChromeInstallMode.profile)
                Text("Chrome Web Store").tag(SetupModel.ChromeInstallMode.store)
            }
            .pickerStyle(.segmented)
            .labelsHidden()

            VStack(spacing: 0) {
                switch model.chromeInstallMode {
                case .profile:
                    StepRow(number: 1, text: "Install the Chrome profile") {
                        Button("Install") { model.onDownloadProfile?() }
                    }
                    Divider().padding(.leading, 52)
                    StepRow(number: 2, text: "Allow in Device Management") {
                        Button("Settings") { model.onOpenDeviceManagement?() }
                    }
                    Divider().padding(.leading, 52)
                    StepRow(number: 3, text: "Restart Chrome") { EmptyView() }
                case .store:
                    StepRow(number: 1, text: "Open the Chrome Web Store") {
                        Button("Open") { model.onOpenStore?() }
                    }
                    Divider().padding(.leading, 52)
                    StepRow(number: 2, text: "Select Add to Chrome") { EmptyView() }
                    Divider().padding(.leading, 52)
                    StepRow(number: 3, text: "Restart Chrome") { EmptyView() }
                }
            }
            .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 14, style: .continuous))

            if model.extensionConnected {
                Button("Done") { model.onDone?() }
                    .buttonStyle(PillButtonStyle(kind: .primary, minWidth: 160))
                    .keyboardShortcut(.defaultAction)
                    .transition(.opacity)
            } else {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Waiting for Chrome").font(.rounded(13, .medium)).foregroundStyle(.secondary)
                }
                .frame(minHeight: 44)
            }
        }
        .padding(36)
        .animation(.easeInOut(duration: 0.25), value: model.extensionConnected)
    }
}

private struct StepRow<Accessory: View>: View {
    let number: Int
    let text: String
    @ViewBuilder let accessory: Accessory

    var body: some View {
        HStack(spacing: 14) {
            Text("\(number)")
                .font(.rounded(13, .bold))
                .foregroundStyle(.white)
                .frame(width: 24, height: 24)
                .background(Theme.accent.gradient, in: Circle())
            Text(text).font(.rounded(14, .medium))
            Spacer(minLength: 8)
            accessory.controlSize(.regular)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .frame(minHeight: 50)
    }
}

/// Window for pairing and the Chrome step.
@MainActor
final class SetupWindowController {
    let model = SetupModel()
    private var window: NSWindow?

    func show(_ step: SetupModel.Step) {
        model.step = step
        if window == nil {
            let w = NSWindow(
                contentRect: .zero, styleMask: [.titled, .closable, .fullSizeContentView], backing: .buffered,
                defer: false)
            w.titlebarAppearsTransparent = true
            w.titleVisibility = .hidden
            w.isMovableByWindowBackground = true
            w.isReleasedWhenClosed = false
            w.contentView = NSHostingView(rootView: SetupRoot(model: model))
            w.center()
            window = w
        }
        NSApp.activate()
        window?.makeKeyAndOrderFront(nil)
        window?.orderFrontRegardless()
    }

    func close() { window?.close() }

    var isVisible: Bool { window?.isVisible ?? false }
}
