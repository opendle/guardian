import Foundation
import GuardianShared
import PCKit
import SafariServices
import SwiftUI
import UIKit

enum RequestPhase: Equatable {
    case idle
    case sending
    case waiting
    case approved
    case denied
    case expired
    case failed
}

@MainActor
final class AppModel: ObservableObject {
    static let unlockSubject = Subject.app(bundleID: "guardian.unlock", name: "Full Unlock")
    static let unpairSubject = Subject.app(bundleID: "guardian.unpair", name: "Unpair iPad")

    @Published var pairing: PairingRecord?
    @Published var config: DeviceConfig?
    @Published var unlock: UnlockState?
    @Published var safariStatus: SafariExtensionStatus?
    @Published var streamConnected = false

    @Published var server = ""
    @Published var code = ""
    @Published var pairError: String?
    @Published var pairBusy = false

    @Published var showUnlockSheet = false
    @Published var unlockCode = ""
    @Published var unlockError: String?
    @Published var unlockBusy = false
    @Published var unlockRequest: RequestPhase = .idle

    @Published var showUnpairSheet = false
    @Published var unpairRequest: RequestPhase = .idle

    private let container: SharedContainer
    private let pairingStore: PairingStore
    private let configStore: JSONFileStore<DeviceConfig>
    private let unlockStore: JSONFileStore<UnlockState>
    private let outboxStore: JSONFileStore<Outbox>
    private let safariStatusStore: JSONFileStore<SafariExtensionStatus>

    private var api: APIClient?
    private var stream: StreamClient?
    private var darwinObserver: DarwinNotifier.Observer?
    private var tickTask: Task<Void, Never>?
    private var requestPollTask: Task<Void, Never>?

    private var sessionID = UUID().uuidString.lowercased()
    private var unlockRequestID: String?
    private var unlockRequestClientID: String?
    private var unpairRequestID: String?
    private var unpairRequestClientID: String?

    init(container: SharedContainer = .shared) {
        self.container = container
        self.pairingStore = container.pairingStore
        self.configStore = container.configStore
        self.unlockStore = container.unlockStore
        self.outboxStore = container.outboxStore
        self.safariStatusStore = container.safariStatusStore

        self.server = pairingStore.lastServerURL ?? ""
        reloadFromSharedContainer()

        darwinObserver = DarwinNotifier.Observer(name: container.stateChangedNotificationName) { [weak self] in
            self?.reloadFromSharedContainer()
        }
    }

    // MARK: Derived state

    var isPaired: Bool { pairing != nil }

    var isUnlocked: Bool {
        unlock?.isActive(now: MonotonicClock.shared.now()) ?? false
    }

    var unlockedUntilDate: Date? {
        guard let unlock, unlock.isActive(now: MonotonicClock.shared.now()) else { return nil }
        return Date() + unlock.until.timeIntervalSince(MonotonicClock.shared.now())
    }

    var safariConnected: Bool { safariStatus != nil }

    var canPair: Bool {
        !pairBusy && normalizedServerURL(server) != nil && String.normalizedPairingCode(code).count == 8
    }

    var canUnlock: Bool {
        !unlockBusy && String.normalizedUnlockCode(unlockCode).count == 6
    }

    // MARK: Scene lifecycle

    func handleScenePhase(_ phase: ScenePhase) {
        switch phase {
        case .active:
            reloadFromSharedContainer()
            startForegroundServices()
        case .background:
            stopForegroundServices()
        case .inactive:
            break
        @unknown default:
            break
        }
    }

    func reloadFromSharedContainer() {
        let loadedPairing = pairingStore.load()
        let pairingChanged = loadedPairing != pairing
        pairing = loadedPairing
        config = configStore.load()
        unlock = unlockStore.load()
        safariStatus = safariStatusStore.load()

        if let unlock, !unlock.isActive(now: MonotonicClock.shared.now()) {
            self.unlock = nil
            unlockStore.delete()
        }

        if pairingChanged {
            if let loadedPairing {
                api = APIClient(
                    serverURL: loadedPairing.serverURL, token: loadedPairing.token, userAgent: GuardianBundle.userAgent)
            } else {
                api = nil
                stopStream()
                server = pairingStore.lastServerURL ?? server
                showUnlockSheet = false
                showUnpairSheet = false
            }
        }
    }

    private func startForegroundServices() {
        if let pairing {
            if api == nil {
                api = APIClient(serverURL: pairing.serverURL, token: pairing.token, userAgent: GuardianBundle.userAgent)
            }
            startStreamIfNeeded()
            Task { await refreshConfig() }
        }
        if tickTask == nil {
            tickTask = Task { @MainActor [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(1))
                    guard !Task.isCancelled, let self else { break }
                    self.tick()
                }
            }
        }
    }

    private func stopForegroundServices() {
        tickTask?.cancel()
        tickTask = nil
        requestPollTask?.cancel()
        requestPollTask = nil
        stopStream()
    }

    private func tick() {
        safariStatus = safariStatusStore.load()
        if let unlock, !unlock.isActive(now: MonotonicClock.shared.now()) {
            self.unlock = nil
            unlockStore.delete()
            DarwinNotifier.post(container.stateChangedNotificationName)
        }
    }

    // MARK: Pairing

    func pair() {
        guard canPair, let url = normalizedServerURL(server) else { return }
        pairError = nil
        pairBusy = true
        let normalizedCode = String.normalizedPairingCode(code)
        let client = APIClient(serverURL: url, token: nil, userAgent: GuardianBundle.userAgent)
        let req = PairRequest(
            code: normalizedCode,
            platform: "ipados",
            osVersion: GuardianBundle.osVersion,
            clientVersion: GuardianBundle.clientVersion,
            hardwareModel: GuardianBundle.hardwareModel)

        Task {
            defer { pairBusy = false }
            do {
                let res = try await client.pair(req)
                let record = PairingRecord(
                    serverURL: url,
                    deviceID: res.deviceID,
                    deviceName: res.deviceName,
                    kidName: res.kid.name,
                    token: res.deviceToken)
                pairingStore.save(record)
                pairing = record
                code = ""
                api = APIClient(serverURL: url, token: res.deviceToken, userAgent: GuardianBundle.userAgent)
                DarwinNotifier.post(container.stateChangedNotificationName)
                startStreamIfNeeded()
                await refreshConfig()
            } catch {
                pairError = Self.pairingErrorMessage(error)
            }
        }
    }

    private static func pairingErrorMessage(_ error: Error) -> String {
        switch error {
        case APIError.http(_, "code_invalid", _, _):
            return "This code is not valid or has expired."
        case APIError.http(429, _, _, _):
            return "Too many attempts. Try again later."
        default:
            return "Could not reach the server."
        }
    }

    // MARK: Unlock & Lock

    func openUnlockSheet() {
        unlockCode = ""
        unlockError = nil
        unlockBusy = false
        if unlockRequest != .waiting {
            unlockRequestClientID = nil
            unlockRequest = .idle
        }
        showUnlockSheet = true
    }

    func submitUnlockCode() {
        guard canUnlock, let api else { return }
        unlockError = nil
        unlockBusy = true
        let normalized = String.normalizedUnlockCode(unlockCode)

        Task {
            defer { unlockBusy = false }
            do {
                let res = try await api.unlock(UnlockRequest(code: normalized, sentAt: Date()))
                applyUnlock(until: res.until)
                unlockCode = ""
                showUnlockSheet = false
            } catch APIError.unpaired {
                handleUnpaired()
            } catch {
                unlockError = Self.unlockErrorMessage(error)
            }
        }
    }

    func requestFullUnlock() {
        guard let api else { return }
        let clientID = unlockRequestClientID ?? UUID().uuidString.lowercased()
        unlockRequestClientID = clientID
        unlockError = nil
        unlockRequest = .sending

        Task {
            do {
                let req = AccessRequestCreate(id: clientID, checkID: nil, subject: Self.unlockSubject, message: nil)
                let created = try await api.createAccessRequest(req)
                unlockRequestClientID = nil
                unlockRequestID = created.requestID
                applyUnlockRequestStatus(created.status, grant: nil)
                if created.status == .pending { startRequestPolling() }
            } catch APIError.unpaired {
                handleUnpaired()
            } catch {
                unlockRequest = .failed
            }
        }
    }

    func lockNow() {
        guard unlock != nil else { return }
        unlock = nil
        unlockStore.delete()
        DarwinNotifier.post(container.stateChangedNotificationName)

        let event = DeviceEvent(type: .relocked, at: Date(), sessionID: sessionID)
        Task {
            guard let api else { return }
            do {
                _ = try await api.events(EventsRequest(sentAt: Date(), events: [event]), timeout: 5)
            } catch APIError.unpaired {
                handleUnpaired()
            } catch {
                var outbox = outboxStore.load() ?? Outbox()
                outbox.add(event)
                outboxStore.save(outbox)
            }
        }
    }

    private func applyUnlock(until: Date) {
        let now = MonotonicClock.shared.now()
        guard until > now else { return }
        let state = UnlockState(startedAt: now, until: until)
        unlock = state
        unlockStore.save(state)
        DarwinNotifier.post(container.stateChangedNotificationName)
    }

    private func applyUnlockRequestStatus(_ status: AccessRequestState, grant: Grant?) {
        switch status {
        case .pending:
            unlockRequest = .waiting
        case .approved:
            unlockRequest = .approved
            unlockRequestID = nil
            if let endsAt = grant?.endsAt {
                applyUnlock(until: endsAt)
            }
            Task {
                try? await Task.sleep(for: .milliseconds(600))
                showUnlockSheet = false
                unlockRequest = .idle
            }
        case .denied:
            unlockRequest = .denied
            unlockRequestID = nil
        case .expired:
            unlockRequest = .expired
            unlockRequestID = nil
        }
    }

    private static func unlockErrorMessage(_ error: Error) -> String {
        if case APIError.http(let status, _, _, _) = error {
            if status == 404 { return "Wrong or expired code." }
            if status == 429 { return "Too many tries. Wait a few minutes." }
        }
        return "Could not reach the server."
    }

    // MARK: Unpair

    func openUnpairSheet() {
        if unpairRequest != .waiting {
            unpairRequestClientID = nil
            unpairRequest = .idle
        }
        showUnpairSheet = true
    }

    func requestUnpair() {
        guard let api else { return }
        let clientID = unpairRequestClientID ?? UUID().uuidString.lowercased()
        unpairRequestClientID = clientID
        unpairRequest = .sending

        Task {
            do {
                let req = AccessRequestCreate(id: clientID, checkID: nil, subject: Self.unpairSubject, message: nil)
                let created = try await api.createAccessRequest(req)
                unpairRequestClientID = nil
                unpairRequestID = created.requestID
                applyUnpairRequestStatus(created.status)
                if created.status == .pending { startRequestPolling() }
            } catch APIError.unpaired {
                handleUnpaired()
            } catch {
                unpairRequest = .failed
            }
        }
    }

    private func applyUnpairRequestStatus(_ status: AccessRequestState) {
        switch status {
        case .pending:
            unpairRequest = .waiting
        case .approved:
            unpairRequest = .approved
            unpairRequestID = nil
            handleUnpaired()
        case .denied:
            unpairRequest = .denied
            unpairRequestID = nil
        case .expired:
            unpairRequest = .expired
            unpairRequestID = nil
        }
    }

    private func handleUnpaired() {
        stopStream()
        requestPollTask?.cancel()
        requestPollTask = nil
        pairingStore.clear()
        configStore.delete()
        unlockStore.delete()
        container.decisionsStore.delete()
        outboxStore.delete()
        pairing = nil
        config = nil
        unlock = nil
        api = nil
        unlockRequestID = nil
        unpairRequestID = nil
        unlockRequest = .idle
        unpairRequest = .idle
        showUnlockSheet = false
        showUnpairSheet = false
        server = pairingStore.lastServerURL ?? server
        DarwinNotifier.post(container.stateChangedNotificationName)
    }

    // MARK: Settings

    var canOpenSafariSettings: Bool {
        if #available(iOS 26.2, *) { return true }
        return false
    }

    func openSafariSettings() {
        if #available(iOS 26.2, *) {
            Task {
                do {
                    try await SFSafariSettings.openExtensionsSettings(
                        forIdentifiers: [GuardianBundle.safariExtensionBundleID])
                } catch {
                    Log.info("open safari settings: \(error)")
                }
            }
        }
    }

    // MARK: Stream & Request Polling

    private func startStreamIfNeeded() {
        guard let api, stream == nil else { return }
        let client = StreamClient(api: api)
        client.onSignal = { [weak self] signal in self?.handleStreamSignal(signal) }
        client.start()
        stream = client
    }

    private func stopStream() {
        stream?.stop()
        stream = nil
        streamConnected = false
    }

    private func handleStreamSignal(_ signal: StreamClient.Signal) {
        switch signal {
        case .connected:
            streamConnected = true
            Task { await refreshConfig() }
        case .disconnected:
            streamConnected = false
        case .event(let event):
            handleStreamEvent(event)
        }
    }

    private func handleStreamEvent(_ event: StreamEvent) {
        switch event {
        case .hello(let version, _):
            if version != config?.configVersion { Task { await refreshConfig() } }
            pollPendingRequestsOnce()
        case .configChanged:
            Task { await refreshConfig() }
        case .requestResolved(let status):
            handleResolvedRequest(status)
        case .unpaired:
            handleUnpaired()
        case .invalidateCache, .message, .messageDismissed, .unknown:
            break
        }
    }

    private func handleResolvedRequest(_ status: AccessRequestStatus) {
        if status.grant?.scope.kind == "unlock" || status.requestID == unlockRequestID {
            applyUnlockRequestStatus(status.status, grant: status.grant)
        } else if status.grant?.scope.kind == "unpair" || status.requestID == unpairRequestID {
            applyUnpairRequestStatus(status.status)
        }
    }

    private func startRequestPolling() {
        guard requestPollTask == nil else { return }
        requestPollTask = Task { @MainActor [weak self] in
            defer { self?.requestPollTask = nil }
            while !Task.isCancelled {
                guard let self, self.unlockRequestID != nil || self.unpairRequestID != nil else { break }
                try? await Task.sleep(for: .seconds(3))
                guard !Task.isCancelled else { break }
                await self.pollPendingRequests()
            }
        }
    }

    private func pollPendingRequestsOnce() {
        Task { await pollPendingRequests() }
    }

    private func pollPendingRequests() async {
        guard let api else { return }
        for id in [unlockRequestID, unpairRequestID].compactMap({ $0 }) {
            do {
                let status = try await api.accessRequest(id)
                if status.status != .pending {
                    handleResolvedRequest(status)
                }
            } catch APIError.unpaired {
                handleUnpaired()
                return
            } catch {
                // Retry on next poll cycle.
            }
        }
    }

    private func refreshConfig() async {
        guard let api else { return }
        do {
            let latest = try await api.config()
            guard pairing?.deviceID == latest.device.id, latest.configVersion >= (config?.configVersion ?? 0) else {
                return
            }
            config = latest
            configStore.save(latest)
            let next = latest.updatedUnlock(unlock, now: MonotonicClock.shared.now())
            if next != unlock {
                unlock = next
                if let next { unlockStore.save(next) } else { unlockStore.delete() }
                DarwinNotifier.post(container.stateChangedNotificationName)
            }
            if latest.kid.name != pairing?.kidName || latest.device.name != pairing?.deviceName {
                pairingStore.update(kidName: latest.kid.name, deviceName: latest.device.name)
                pairing?.kidName = latest.kid.name
                pairing?.deviceName = latest.device.name
                DarwinNotifier.post(container.stateChangedNotificationName)
            }
        } catch APIError.unpaired {
            handleUnpaired()
        } catch {
            Log.info("config: \(error)")
        }
    }
}
