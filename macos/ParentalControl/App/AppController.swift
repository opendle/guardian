import AppKit
import PCKit

@main
@MainActor
final class AppController: NSObject, NSApplicationDelegate {
    enum Health: Equatable {
        case unpaired
        case ok
        case warning(String)
        case unlocked(Date)
    }

    let env = AppEnvironment.current
    private(set) var agent: Agent!
    private var menuBar: MenuBar?
    private let setup = SetupWindowController()
    private let updater = Updater()
    private var signalSources: [DispatchSourceSignal] = []
    private var terminating = false
    private var unlockRequestClientID: String?
    private var unpairRequestClientID: String?

    static func main() {
        let app = NSApplication.shared
        let delegate = AppController()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        app.mainMenu = editMenu()
        app.run()
    }

    /// An accessory app shows no menu bar, but key equivalents (Cmd-V in the pairing fields) still come from
    /// `mainMenu`. Without it, paste, copy, cut, select all and undo do nothing.
    private static func editMenu() -> NSMenu {
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        let redo = edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        let editItem = NSMenuItem(title: "Edit", action: nil, keyEquivalent: "")
        editItem.submenu = edit
        let main = NSMenu()
        main.addItem(NSMenuItem(title: "", action: nil, keyEquivalent: ""))  // app menu slot
        main.addItem(editItem)
        return main
    }

    private var showNotification: Notification.Name { .init(env.bundleID + ".show") }

    func applicationDidFinishLaunching(_ notification: Notification) {
        #if DEBUG
            Snapshots.runIfRequested()
        #endif
        var others = NSRunningApplication.runningApplications(withBundleIdentifier: env.bundleID)
            .filter { $0 != .current }
        if !others.isEmpty, LaunchAgent.launchedByLaunchd {
            // A copy opened by hand starts launchd, then exits: wait for it instead of handing off to it.
            let deadline = Date() + 3
            while Date() < deadline, others.contains(where: { !$0.isTerminated }) {
                RunLoop.current.run(until: Date() + 0.1)
            }
            others = others.filter { !$0.isTerminated }
        }
        if !others.isEmpty {
            handOff()
            return
        }
        if !LaunchAgent.launchedByLaunchd, LaunchAgent.register() {
            handOff()
            return
        }

        agent = Agent()
        agent.onUnpaired = { [weak self] in self?.showPairing() }
        agent.onStateChange = { [weak self] in self?.stateChanged() }
        agent.onUnlockRequestChanged = { [weak self] s in self?.handleUnlockRequestStatus(s) }
        agent.onUnpairRequestChanged = { [weak self] s in self?.handleUnpairRequestStatus(s) }
        updater.willInstall = { [weak self] in self?.agent.noteStopReason(.update) }
        agent.startExtensionServer()
        menuBar = MenuBar(app: self)
        wireSetup()
        installSignalHandlers()
        DistributedNotificationCenter.default().addObserver(
            forName: showNotification, object: nil, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self else { return }
                if self.isPaired { self.menuBar?.open() } else { self.showPairing() }
            }
        }

        if let p = PairingStore.load() {
            agent.start(with: p)
            updater.start(serverURL: p.serverURL)
        } else {
            #if DEBUG
                if autoPair() { return }
            #endif
            showPairing()
        }
    }

    #if DEBUG
        /// Dev only: `PC_PAIR_SERVER` + `PC_PAIR_CODE` pair at launch without a window.
        private func autoPair() -> Bool {
            let e = ProcessInfo.processInfo.environment
            guard let server = e["PC_PAIR_SERVER"].flatMap(normalizedServerURL), let code = e["PC_PAIR_CODE"] else {
                return false
            }
            pair(url: server, code: String.normalizedPairingCode(code))
            return true
        }
    #endif

    /// Another copy (or launchd) runs the app: show it and exit without lifecycle events.
    private func handOff() {
        DistributedNotificationCenter.default().postNotificationName(
            showNotification, object: nil, userInfo: nil, deliverImmediately: true)
        exit(0)
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let agent, !terminating else { return .terminateNow }
        terminating = true
        let reason = Lifecycle.currentQuitReason()
        Task {
            await agent.stop(reason: reason)
            NSApp.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }

    private func installSignalHandlers() {
        for sig in [SIGTERM, SIGINT, SIGHUP] {
            signal(sig, SIG_IGN)
            let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            src.setEventHandler { [weak self] in
                MainActor.assumeIsolated {
                    guard let self, !self.terminating else { return }
                    self.terminating = true
                    Task {
                        await self.agent.stop(reason: .signal)
                        exit(0)
                    }
                }
            }
            src.resume()
            signalSources.append(src)
        }
    }

    // MARK: State

    var isPaired: Bool { agent?.pairing != nil }
    var canCheckForUpdates: Bool { updater.canCheckForUpdates }

    func checkForUpdates() { updater.checkForUpdates() }

    func showAbout() {
        NSApp.activate()
        NSApp.orderFrontStandardAboutPanel(nil)
    }

    func copyVersion() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(env.clientVersion, forType: .string)
    }

    var health: Health {
        guard let agent, agent.pairing != nil else { return .unpaired }
        if agent.isUnlocked, let u = agent.unlock {
            return .unlocked(Date() + u.until.timeIntervalSince(MonotonicClock.shared.now()))
        }
        if agent.extensionStatus == .missing { return .warning("Chrome extension off") }
        if !agent.streamConnected { return .warning("Offline") }
        return .ok
    }

    private func stateChanged() {
        menuBar?.refresh()
        let connected = !agent.hub.instances.isEmpty
        setup.model.extensionConnected = connected
    }

    // MARK: Setup window

    private func wireSetup() {
        let m = setup.model
        m.server = PairingStore.lastServerURL ?? ""
        m.onPair = { [weak self] url, code in self?.pair(url: url, code: code) }
        m.onDownloadProfile = { [weak self] in self?.downloadChromeProfile() }
        m.onOpenDeviceManagement = { [weak self] in self?.openDeviceManagement() }
        m.onOpenStore = { [weak self] in self?.agent.openInChrome(ExtensionProtocol.storeURL) }
        m.onDone = { [weak self] in self?.setup.close() }
        m.onUnlock = { [weak self] code in self?.unlock(code: code) }
        m.onRequestUnlock = { [weak self] in self?.requestFullUnlock() }
        m.onRequestUnpair = { [weak self] in self?.requestUnpair() }
    }

    func showPairing() {
        setup.model.busy = false
        if setup.model.server.isEmpty, let last = PairingStore.lastServerURL {
            setup.model.server = last
        }
        setup.model.code = ""
        setup.model.error = nil
        unpairRequestClientID = nil
        setup.model.unpairRequest = .idle
        setup.show(.pair)
    }

    func showUnlock() {
        setup.model.busy = false
        setup.model.unlockCode = ""
        setup.model.error = nil
        if setup.model.unlockRequest != .waiting {
            unlockRequestClientID = nil
            setup.model.unlockRequest = .idle
        }
        setup.show(.unlock)
    }

    private func requestFullUnlock() {
        let id = unlockRequestClientID ?? UUID().uuidString.lowercased()
        unlockRequestClientID = id
        setup.model.error = nil
        setup.model.unlockRequest = .sending
        Task {
            do {
                let r = try await agent.requestFullUnlock(id: id)
                unlockRequestClientID = nil
                handleUnlockRequestStatus(r.status)
            } catch {
                setup.model.unlockRequest = .failed
            }
        }
    }

    private func handleUnlockRequestStatus(_ status: AccessRequestState) {
        switch status {
        case .pending: setup.model.unlockRequest = .waiting
        case .approved:
            setup.model.unlockRequest = .approved
            Task {
                try? await Task.sleep(for: .milliseconds(600))
                if setup.model.step == .unlock {
                    setup.close()
                    setup.model.unlockRequest = .idle
                }
            }
        case .denied: setup.model.unlockRequest = .denied
        case .expired: setup.model.unlockRequest = .expired
        }
    }

    private func unlock(code: String) {
        Task {
            do {
                try await agent.unlock(code: code)
                setup.model.busy = false
                setup.close()
            } catch {
                setup.model.busy = false
                setup.model.error = Self.unlockError(error)
            }
        }
    }

    private static func unlockError(_ error: Error) -> String {
        if case APIError.http(let status, _, _, _) = error {
            if status == 404 { return "Wrong or expired code." }
            if status == 429 { return "Too many tries. Wait a few minutes." }
        }
        return "Cannot reach the server."
    }

    func showChromeSetup() {
        setup.model.extensionConnected = !agent.hub.instances.isEmpty
        setup.show(.chrome)
    }

    func downloadChromeProfile() {
        guard let serverURL = agent.pairing?.serverURL else {
            agent.openInChrome(ExtensionProtocol.storeURL)
            return
        }
        let remote = serverURL.appendingPathComponent("api/chrome-policy.mobileconfig")
        Task {
            do {
                let (data, response) = try await URLSession.shared.data(from: remote)
                guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode), !data.isEmpty
                else {
                    NSWorkspace.shared.open(remote)
                    return
                }
                let file = FileManager.default.temporaryDirectory
                    .appendingPathComponent("guardian-chrome.mobileconfig")
                try data.write(to: file, options: .atomic)
                NSWorkspace.shared.open(file)
                try? await Task.sleep(for: .milliseconds(600))
                openDeviceManagement()
            } catch {
                NSWorkspace.shared.open(remote)
            }
        }
    }

    func openDeviceManagement() {
        guard let url = URL(string: "x-apple.systempreferences:com.apple.Profiles-Settings.extension") else { return }
        NSWorkspace.shared.open(url)
    }

    func revealExtensionFolder() {
        let dir = env.extensionDir
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(dir.path, forType: .string)
        NSWorkspace.shared.activateFileViewerSelecting([dir])
    }

    private func pair(url: URL, code: String) {
        let client = APIClient(serverURL: url, token: nil, userAgent: env.userAgent)
        let req = PairRequest(
            code: code, osVersion: SystemMonitor.osVersion, clientVersion: env.clientVersion,
            hardwareModel: SystemMonitor.hardwareModel)
        Task {
            defer { setup.model.busy = false }
            do {
                let r = try await client.pair(req)
                let p = Pairing(
                    serverURL: url, deviceID: r.deviceID, deviceName: r.deviceName, kidName: r.kid.name,
                    token: r.deviceToken)
                PairingStore.save(p)
                PairingStore.lastServerURL = url.absoluteString
                agent.start(with: p)
                updater.start(serverURL: url)
                Log.info("paired with \(r.kid.name) as \(r.deviceName)")
                setup.model.kidName = r.kid.name
                setup.model.step = .paired
                stateChanged()
            } catch {
                Log.info("pairing failed: \(error)")
                switch error {
                case APIError.http(_, "code_invalid", _, _):
                    setup.model.error = "This code is not valid or has expired."
                case APIError.http(429, _, _, _): setup.model.error = "Too many attempts. Try again later."
                default: setup.model.error = "Could not reach the server."
                }
            }
        }
    }

    func showUnpair() {
        setup.model.error = nil
        if setup.model.unpairRequest != .waiting {
            unpairRequestClientID = nil
            setup.model.unpairRequest = .idle
        }
        setup.show(.unpair)
    }

    private func requestUnpair() {
        let id = unpairRequestClientID ?? UUID().uuidString.lowercased()
        unpairRequestClientID = id
        setup.model.error = nil
        setup.model.unpairRequest = .sending
        Task {
            do {
                let r = try await agent.requestUnpair(id: id)
                unpairRequestClientID = nil
                handleUnpairRequestStatus(r.status)
            } catch {
                setup.model.unpairRequest = .failed
            }
        }
    }

    private func handleUnpairRequestStatus(_ status: AccessRequestState) {
        switch status {
        case .pending: setup.model.unpairRequest = .waiting
        case .approved: setup.model.unpairRequest = .approved
        case .denied: setup.model.unpairRequest = .denied
        case .expired: setup.model.unpairRequest = .expired
        }
    }
}
