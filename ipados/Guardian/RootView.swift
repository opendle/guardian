import GuardianShared
import PCKit
import SwiftUI

struct RootView: View {
    @ObservedObject var model: AppModel

    var body: some View {
        ZStack {
            Color(.systemGroupedBackground).ignoresSafeArea()
            ScrollView {
                VStack(spacing: 24) {
                    if let pairing = model.pairing {
                        PairedDashboard(model: model, pairing: pairing)
                    } else {
                        PairScreen(model: model)
                    }
                }
                .frame(maxWidth: 520)
                .frame(maxWidth: .infinity)
                .padding(.horizontal, 28)
                .padding(.vertical, 48)
            }
        }
        .animation(.spring(response: 0.4, dampingFraction: 0.88), value: model.isPaired)
        .sheet(isPresented: $model.showUnlockSheet) {
            UnlockSheet(model: model)
                .presentationDetents([.medium])
        }
        .sheet(isPresented: $model.showUnpairSheet) {
            UnpairSheet(model: model)
                .presentationDetents([.medium])
        }
    }
}

// MARK: Unpaired

private struct PairScreen: View {
    @ObservedObject var model: AppModel
    @FocusState private var focus: Field?
    enum Field { case server, code }

    var body: some View {
        VStack(spacing: 28) {
            HeroHeader(symbol: "lock.shield.fill", tint: Theme.accent, title: "Pair This iPad")

            VStack(spacing: 12) {
                StyledInput(
                    placeholder: "Server address",
                    text: $model.server,
                    keyboardType: .URL,
                    autocapitalization: .never
                )
                .focused($focus, equals: .server)
                .submitLabel(.next)
                .onSubmit { focus = .code }

                StyledInput(
                    placeholder: "Device code",
                    text: $model.code,
                    monospaced: true,
                    keyboardType: .asciiCapable,
                    autocapitalization: .characters
                )
                .focused($focus, equals: .code)
                .submitLabel(.done)
                .onChange(of: model.code) { _, value in
                    let formatted = String.displayPairingCode(value)
                    if formatted != value { model.code = formatted }
                }
                .onSubmit { model.pair() }

                if let error = model.pairError {
                    Text(error)
                        .font(.rounded(14, .medium))
                        .foregroundStyle(.red)
                        .multilineTextAlignment(.center)
                        .padding(.top, 4)
                        .transition(.opacity)
                }
            }
            .padding(20)
            .background(
                Color(.secondarySystemGroupedBackground),
                in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))

            Button(action: model.pair) {
                if model.pairBusy {
                    ProgressView().tint(.white)
                } else {
                    Text("Pair")
                }
            }
            .buttonStyle(PillButtonStyle(kind: .primary, minWidth: 180))
            .disabled(!model.canPair)
        }
        .onAppear { focus = model.server.isEmpty ? .server : .code }
    }
}

// MARK: Paired

private struct PairedDashboard: View {
    @ObservedObject var model: AppModel
    let pairing: PairingRecord

    var body: some View {
        VStack(spacing: 22) {
            statusHeader
            summaryCard
            safariCard
            actionButtons
        }
    }

    @ViewBuilder
    private var statusHeader: some View {
        if let until = model.unlockedUntilDate {
            let formatted = until.formatted(date: .omitted, time: .shortened)
            HeroHeader(symbol: "lock.open.fill", tint: Theme.warm, title: "Unlocked until \(formatted)")
        } else {
            HeroHeader(symbol: "checkmark.shield.fill", tint: Theme.calm, title: "Protected")
        }
    }

    private var summaryCard: some View {
        VStack(spacing: 0) {
            SummaryRow(label: "Kid", value: pairing.kidName)
            Divider().padding(.leading, 18)
            SummaryRow(label: "Device", value: pairing.deviceName)
            Divider().padding(.leading, 18)
            SummaryRow(label: "Server", value: pairing.serverURL.host() ?? pairing.serverURL.absoluteString)
        }
        .background(
            Color(.secondarySystemGroupedBackground),
            in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
    }

    private var safariCard: some View {
        VStack(spacing: 16) {
            HStack(spacing: 12) {
                Image(systemName: "safari.fill")
                    .font(.system(size: 20, weight: .semibold))
                    .foregroundStyle(Theme.accent)
                Text("Safari Extension")
                    .font(.rounded(17, .semibold))
                Spacer()
                StatusBadge(connected: model.safariConnected)
            }
            .padding(.horizontal, 18)
            .padding(.top, 18)
            .padding(.bottom, model.safariConnected ? 18 : 0)

            if !model.safariConnected {
                VStack(spacing: 0) {
                    StepRow(number: 1, text: "Open Settings")
                    Divider().padding(.leading, 56)
                    StepRow(number: 2, text: "Apps > Safari > Extensions > Guardian")
                    Divider().padding(.leading, 56)
                    StepRow(number: 3, text: "Allow on All Websites")
                }
                .padding(.bottom, model.canOpenSafariSettings ? 0 : 10)

                if model.canOpenSafariSettings {
                    Button("Open Safari Settings", action: model.openSafariSettings)
                        .buttonStyle(PillButtonStyle(kind: .secondary, fullWidth: true))
                        .padding(.horizontal, 18)
                        .padding(.bottom, 18)
                }
            }
        }
        .background(
            Color(.secondarySystemGroupedBackground),
            in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
    }

    private var actionButtons: some View {
        VStack(spacing: 12) {
            if model.isUnlocked {
                Button("Lock Now", action: model.lockNow)
                    .buttonStyle(PillButtonStyle(kind: .primary, fullWidth: true))
            } else {
                Button("Unlock This iPad", action: model.openUnlockSheet)
                    .buttonStyle(PillButtonStyle(kind: .primary, fullWidth: true))
            }

            Button("Unpair This iPad", action: model.openUnpairSheet)
                .buttonStyle(PillButtonStyle(kind: .quiet))
        }
        .padding(.top, 4)
    }
}

// MARK: Sheets

private struct UnlockSheet: View {
    @ObservedObject var model: AppModel
    @FocusState private var focused: Bool

    var body: some View {
        VStack(spacing: 24) {
            HeroHeader(symbol: "lock.open.fill", tint: Theme.warm, title: "Unlock This iPad")

            VStack(spacing: 10) {
                StyledInput(
                    placeholder: "Unlock code",
                    text: $model.unlockCode,
                    monospaced: true,
                    keyboardType: .numberPad,
                    autocapitalization: .never
                )
                .focused($focused)
                .onChange(of: model.unlockCode) { _, value in
                    let formatted = String.displayUnlockCode(value)
                    if formatted != value { model.unlockCode = formatted }
                }
                .onSubmit { model.submitUnlockCode() }

                if let error = model.unlockError {
                    Text(error)
                        .font(.rounded(14, .medium))
                        .foregroundStyle(.red)
                        .multilineTextAlignment(.center)
                }
            }

            HStack(spacing: 12) {
                if model.unlockRequest == .idle {
                    Button("Ask a parent", action: model.requestFullUnlock)
                        .buttonStyle(PillButtonStyle(kind: .secondary, minWidth: 150))
                        .disabled(model.unlockBusy)
                }
                Button(action: model.submitUnlockCode) {
                    if model.unlockBusy {
                        ProgressView().tint(.white)
                    } else {
                        Text("Unlock")
                    }
                }
                .buttonStyle(PillButtonStyle(kind: .primary, minWidth: 150))
                .disabled(!model.canUnlock)
            }

            if model.unlockRequest != .idle {
                RequestStatusPill(phase: model.unlockRequest, onRetry: model.requestFullUnlock)
            }
        }
        .padding(32)
        .animation(.spring(response: 0.35, dampingFraction: 0.85), value: model.unlockRequest)
        .onAppear { focused = true }
    }
}

private struct UnpairSheet: View {
    @ObservedObject var model: AppModel

    var body: some View {
        VStack(spacing: 28) {
            HeroHeader(symbol: "shield.slash.fill", tint: Theme.warm, title: "Unpair This iPad")
            if model.unpairRequest == .idle {
                Button("Ask a parent", action: model.requestUnpair)
                    .buttonStyle(PillButtonStyle(kind: .primary, minWidth: 180))
            } else {
                RequestStatusPill(phase: model.unpairRequest, onRetry: model.requestUnpair)
            }
        }
        .padding(32)
        .animation(.spring(response: 0.35, dampingFraction: 0.85), value: model.unpairRequest)
    }
}

// MARK: Shared Components

private struct SummaryRow: View {
    let label: String
    let value: String

    var body: some View {
        HStack {
            Text(label)
                .font(.rounded(15, .medium))
                .foregroundStyle(.secondary)
            Spacer(minLength: 16)
            Text(value)
                .font(.rounded(15, .semibold))
                .lineLimit(1)
                .truncationMode(.middle)
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 14)
    }
}

private struct StatusBadge: View {
    let connected: Bool

    var body: some View {
        HStack(spacing: 6) {
            Circle()
                .fill(connected ? Theme.calm : Theme.warm)
                .frame(width: 8, height: 8)
            Text(connected ? "Connected" : "Off")
                .font(.rounded(13, .semibold))
                .foregroundStyle(connected ? Theme.calm : Theme.warm)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .background((connected ? Theme.calm : Theme.warm).opacity(0.14), in: Capsule())
    }
}

private struct StepRow: View {
    let number: Int
    let text: String

    var body: some View {
        HStack(spacing: 14) {
            Text("\(number)")
                .font(.rounded(13, .bold))
                .foregroundStyle(.white)
                .frame(width: 26, height: 26)
                .background(Theme.accent.gradient, in: Circle())
            Text(text)
                .font(.rounded(15, .medium))
            Spacer()
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 12)
    }
}

private struct StyledInput: View {
    let placeholder: String
    @Binding var text: String
    var monospaced = false
    var keyboardType: UIKeyboardType = .default
    var autocapitalization: TextInputAutocapitalization = .never

    var body: some View {
        TextField(placeholder, text: $text)
            .font(monospaced ? .rounded(18, .semibold) : .rounded(16))
            .tracking(monospaced && !text.isEmpty ? 2 : 0)
            .multilineTextAlignment(.center)
            .keyboardType(keyboardType)
            .textInputAutocapitalization(autocapitalization)
            .autocorrectionDisabled()
            .padding(.vertical, 14)
            .padding(.horizontal, 16)
            .background(Color(.tertiarySystemFill), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }
}

private struct RequestStatusPill: View {
    let phase: RequestPhase
    let onRetry: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            switch phase {
            case .sending, .waiting:
                ProgressView()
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
                Button("Ask again", action: onRetry)
            case .failed:
                Image(systemName: "wifi.exclamationmark").foregroundStyle(Theme.warm)
                Text("Could not send")
                Button("Try again", action: onRetry)
            case .idle:
                EmptyView()
            }
        }
        .font(.rounded(14, .semibold))
        .padding(.horizontal, 18)
        .frame(minHeight: 42)
        .background(Color(.tertiarySystemFill), in: Capsule())
    }
}
