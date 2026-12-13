#if DEBUG
    import AppKit
    import PCKit
    import SwiftUI

    /// Dev only: `PC_SNAPSHOT_DIR=<dir>` renders every kid-facing and setup screen to PNG files and
    /// exits, so the UI can be reviewed without covering the screen.
    @MainActor
    enum Snapshots {
        static func runIfRequested() {
            guard let dir = ProcessInfo.processInfo.environment["PC_SNAPSHOT_DIR"] else { return }
            let out = URL(fileURLWithPath: dir, isDirectory: true)
            try? FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
            let icon = NSWorkspace.shared.icon(forFile: "/System/Applications/TextEdit.app")
            let chrome = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.google.Chrome")
                .map { NSWorkspace.shared.icon(forFile: $0.path) }
            let t = TargetInfo(key: "app:com.apple.TextEdit", name: "TextEdit", icon: icon)
            let reason = "Games are blocked until 18:00."
            let overlays: [(String, OverlayContent, String)] = [
                ("block", .block(t, reason: reason, request: .idle), ""),
                ("block-composing", .block(t, reason: reason, request: .composing), "Can I finish my homework?"),
                ("block-waiting", .block(t, reason: reason, request: .waiting), ""),
                ("block-denied", .block(t, reason: nil, request: .denied), ""),
                ("block-expired", .block(t, reason: reason, request: .expired), ""),
                ("challenge", .challenge(t, reason: "You used AI chat for 45 minutes today.", request: .idle), ""),
                (
                    "challenge-composing",
                    .challenge(t, reason: "You used AI chat for 45 minutes today.", request: .composing),
                    "Can I finish my homework?"
                ),
                ("extension-missing", .extensionMissing(icon: chrome), ""),
            ]
            for (name, content, message) in overlays {
                let m = OverlayModel()
                m.content = content
                m.message = message
                render(OverlayRoot(model: m, showsCard: true, snapshot: true), size: CGSize(width: 1280, height: 800))
                    .flatMap { try? $0.write(to: out.appendingPathComponent("overlay-\(name).png")) }
            }
            let sampleMsg = KidMessage(
                id: "msg-1", senderName: "Vincent", body: "Dinner in 10 minutes! Please wrap up what you are doing.",
                createdAt: Date(), expiresAt: Date().addingTimeInterval(86400))
            let messages: [(String, MessagePhase, String)] = [
                ("reading", .reading, ""),
                ("replying", .replying, "Almost done, coming down in 2 min!"),
                ("sent", .sent, ""),
                ("failed", .failed, "Coming down now!"),
            ]
            for (name, phase, reply) in messages {
                let m = MessageModel()
                m.message = sampleMsg
                m.phase = phase
                m.reply = reply
                let view = ZStack(alignment: .topTrailing) {
                    LinearGradient(
                        colors: [Color(red: 0.55, green: 0.62, blue: 0.75), Color(red: 0.82, green: 0.74, blue: 0.66)],
                        startPoint: .topLeading, endPoint: .bottomTrailing)
                    MessageCardView(model: m, message: sampleMsg)
                        .padding(.top, 20)
                        .padding(.trailing, 20)
                        .environment(\.colorScheme, .dark)
                }
                render(view, size: CGSize(width: 520, height: 340))
                    .flatMap { try? $0.write(to: out.appendingPathComponent("message-\(name).png")) }
            }
            let setups: [(String, SetupModel.Step, (SetupModel) -> Void)] = [
                ("pair", .pair, { _ in }),
                (
                    "pair-error", .pair,
                    {
                        $0.server = "https://pc.example.com"
                        $0.code = "7KQM-4XPN"
                        $0.error = "This code is not valid or has expired."
                    }
                ),
                ("paired", .paired, { $0.kidName = "Alice" }),
                ("chrome", .chrome, { _ in }),
                ("chrome-store", .chrome, { $0.chromeInstallMode = .store }),
                ("chrome-connected", .chrome, { $0.extensionConnected = true }),
                ("unlock", .unlock, { $0.unlockCode = "482 913" }),
                (
                    "unlock-error", .unlock,
                    {
                        $0.unlockCode = "482 913"
                        $0.error = "Wrong or expired code."
                    }
                ),
                ("unpair", .unpair, { _ in }),
                ("unpair-waiting", .unpair, { $0.unpairRequest = .waiting }),
            ]
            for (name, step, configure) in setups {
                let m = SetupModel()
                m.step = step
                configure(m)
                for scheme in [ColorScheme.light, .dark] {
                    let view = SetupRoot(model: m).background(Color(nsColor: .windowBackgroundColor))
                        .environment(\.colorScheme, scheme)
                    render(view, size: nil, appearance: scheme == .dark ? .darkAqua : .aqua)
                        .flatMap {
                            try? $0.write(
                                to: out.appendingPathComponent(
                                    "setup-\(name)-\(scheme == .dark ? "dark" : "light").png"))
                        }
                }
            }
            exit(0)
        }

        private static func render(
            _ view: some View, size: CGSize?, appearance: NSAppearance.Name = .darkAqua
        ) -> Data? {
            let host = NSHostingView(rootView: view)
            host.appearance = NSAppearance(named: appearance)
            let s = size ?? host.fittingSize
            host.frame = CGRect(origin: .zero, size: s)
            let window = NSWindow(contentRect: host.frame, styleMask: [.borderless], backing: .buffered, defer: false)
            window.appearance = host.appearance
            window.contentView = host
            host.layoutSubtreeIfNeeded()
            RunLoop.main.run(until: Date() + 0.3)
            guard let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) else { return nil }
            host.cacheDisplay(in: host.bounds, to: rep)
            return rep.representation(using: .png, properties: [:])
        }
    }
#endif
