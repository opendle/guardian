import Darwin
import Foundation
import PCKit
import Security

/// App and extension metadata shared across processes on iPadOS.
public enum GuardianBundle {
    public static let prodBundleID = "io.github.tubededentifrice.ParentalControl"
    public static let prodAppGroupID = "group.io.github.tubededentifrice.ParentalControl"
    public static let devAppGroupID = "group.io.github.tubededentifrice.ParentalControl.dev"

    /// Host app bundle ID (strips `.safari` or other extension suffixes).
    public static var appBundleID: String {
        let raw = Bundle.main.bundleIdentifier ?? prodBundleID
        if raw.hasSuffix(".safari") { return String(raw.dropLast(".safari".count)) }
        return raw
    }

    public static var safariExtensionBundleID: String { "\(appBundleID).safari" }

    public static var isDev: Bool { appBundleID != prodBundleID }

    public static var appGroupID: String {
        if let configured = Bundle.main.infoDictionary?["PCAppGroup"] as? String, !configured.isEmpty {
            return configured
        }
        return isDev ? devAppGroupID : prodAppGroupID
    }

    public static var appVersion: String {
        Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.0.1"
    }

    public static var buildNumber: String {
        Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "1"
    }

    /// Version reported to the server (includes build number so updates show on the Devices page).
    public static var clientVersion: String {
        buildNumber.isEmpty || buildNumber == "0" ? appVersion : "\(appVersion) (\(buildNumber))"
    }

    /// Version stamped into the Safari Web Extension manifest at build time.
    public static var extensionVersion: String {
        "\(appVersion).\(buildNumber)"
    }

    public static var userAgent: String {
        APIClient.userAgent(clientVersion: appVersion)
    }

    public static var osVersion: String {
        let v = ProcessInfo.processInfo.operatingSystemVersion
        return v.patchVersion > 0
            ? "\(v.majorVersion).\(v.minorVersion).\(v.patchVersion)" : "\(v.majorVersion).\(v.minorVersion)"
    }

    public static var hardwareModel: String? {
        #if targetEnvironment(simulator)
            if let sim = ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"], !sim.isEmpty {
                return sim
            }
        #endif
        var system = utsname()
        guard uname(&system) == 0 else { return nil }
        let model = withUnsafeBytes(of: &system.machine) { raw in
            String(decoding: raw.prefix { $0 != 0 }, as: UTF8.self)
        }
        return model.isEmpty ? nil : model
    }

    public static var bootTime: Date {
        var tv = timeval()
        var size = MemoryLayout<timeval>.size
        var mib: [Int32] = [CTL_KERN, KERN_BOOTTIME]
        guard sysctl(&mib, 2, &tv, &size, nil, 0) == 0 else { return Date() }
        return Date(timeIntervalSince1970: TimeInterval(tv.tv_sec) + TimeInterval(tv.tv_usec) / 1_000_000)
    }
}

/// Pairing record shared between the main app and extensions.
public struct PairingRecord: Codable, Sendable, Equatable {
    public var serverURL: URL
    public var deviceID: String
    public var deviceName: String
    public var kidName: String
    public var token: String

    public init(serverURL: URL, deviceID: String, deviceName: String, kidName: String, token: String) {
        self.serverURL = serverURL
        self.deviceID = deviceID
        self.deviceName = deviceName
        self.kidName = kidName
        self.token = token
    }
}

/// Last known Safari Web Extension activity, read by the main app UI.
public struct SafariExtensionStatus: Codable, Sendable, Equatable {
    public var extensionVersion: String?
    public var instanceID: String?
    public var lastSeenAt: Date
    public var windowFocused: Bool
    public var activeSubjectKey: String?

    enum CodingKeys: String, CodingKey {
        case extensionVersion = "extension_version"
        case instanceID = "instance_id"
        case lastSeenAt = "last_seen_at"
        case windowFocused = "window_focused"
        case activeSubjectKey = "active_subject_key"
    }

    public init(
        extensionVersion: String?, instanceID: String?, lastSeenAt: Date, windowFocused: Bool,
        activeSubjectKey: String? = nil
    ) {
        self.extensionVersion = extensionVersion
        self.instanceID = instanceID
        self.lastSeenAt = lastSeenAt
        self.windowFocused = windowFocused
        self.activeSubjectKey = activeSubjectKey
    }
}

/// App Group directory and shared file paths used by the app, Safari extension, and future Option B extensions.
public struct SharedContainer: Sendable {
    public static let shared = SharedContainer()

    public let rootURL: URL
    public let appGroupID: String
    public let keychainService: String
    public let keychainAccessGroup: String?
    public let useFileTokenStorage: Bool

    public init(
        appGroupID: String = GuardianBundle.appGroupID,
        keychainService: String = GuardianBundle.appBundleID,
        keychainAccessGroup: String? = nil
    ) {
        self.appGroupID = appGroupID
        self.keychainService = keychainService
        self.keychainAccessGroup = keychainAccessGroup
        if let groupURL = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: appGroupID) {
            self.rootURL = groupURL.appendingPathComponent("Guardian", isDirectory: true)
        } else {
            let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            self.rootURL = support.appendingPathComponent(keychainService, isDirectory: true)
        }
        #if DEBUG || targetEnvironment(simulator)
            self.useFileTokenStorage = true
        #else
            self.useFileTokenStorage = false
        #endif
    }

    /// Explicit directory initializer for unit tests.
    public init(
        directory: URL,
        appGroupID: String = GuardianBundle.devAppGroupID,
        keychainService: String = GuardianBundle.appBundleID,
        keychainAccessGroup: String? = nil,
        useFileTokenStorage: Bool = true
    ) {
        self.rootURL = directory
        self.appGroupID = appGroupID
        self.keychainService = keychainService
        self.keychainAccessGroup = keychainAccessGroup
        self.useFileTokenStorage = useFileTokenStorage
    }

    public var stateChangedNotificationName: String {
        "\(appGroupID).stateChanged"
    }

    public func file(_ name: String) -> URL {
        rootURL.appendingPathComponent(name)
    }

    public var pairingMetadataURL: URL { file("pairing.json") }
    public var lastServerURLFile: URL { file("last-server-url.json") }
    public var tokenFileURL: URL { file("device-token") }
    public var configURL: URL { file("config.json") }
    public var decisionsURL: URL { file("decisions.json") }
    public var outboxURL: URL { file("outbox.json") }
    public var unlockURL: URL { file("unlock.json") }
    public var safariStatusURL: URL { file("safari-status.json") }
    public var shieldPolicyURL: URL { file("shield-policy.json") }

    public var pairingStore: PairingStore { PairingStore(container: self) }
    public var configStore: JSONFileStore<DeviceConfig> { JSONFileStore(url: configURL) }
    public var decisionsStore: JSONFileStore<DecisionCache> { JSONFileStore(url: decisionsURL) }
    public var outboxStore: JSONFileStore<Outbox> { JSONFileStore(url: outboxURL) }
    public var unlockStore: JSONFileStore<UnlockState> { JSONFileStore(url: unlockURL) }
    public var safariStatusStore: JSONFileStore<SafariExtensionStatus> { JSONFileStore(url: safariStatusURL) }
    public var shieldPolicyStore: FileShieldPolicyStore { FileShieldPolicyStore(container: self) }
}

/// Pairing persistence: metadata in the shared container, device token in Keychain (Release) or 0600 file (Debug/Simulator).
public struct PairingStore: Sendable {
    private static let account = "device_token"
    public let container: SharedContainer

    private struct Metadata: Codable {
        var serverURL: URL
        var deviceID: String
        var deviceName: String
        var kidName: String
    }

    private struct LastServer: Codable {
        var url: String
    }

    public init(container: SharedContainer = .shared) {
        self.container = container
    }

    private var metadataStore: JSONFileStore<Metadata> {
        JSONFileStore(url: container.pairingMetadataURL)
    }

    private var lastServerStore: JSONFileStore<LastServer> {
        JSONFileStore(url: container.lastServerURLFile)
    }

    public func load() -> PairingRecord? {
        guard let meta = metadataStore.load(), let token = readToken(), !token.isEmpty else { return nil }
        return PairingRecord(
            serverURL: meta.serverURL, deviceID: meta.deviceID, deviceName: meta.deviceName, kidName: meta.kidName,
            token: token)
    }

    public func save(_ record: PairingRecord) {
        writeToken(record.token)
        let meta = Metadata(
            serverURL: record.serverURL, deviceID: record.deviceID, deviceName: record.deviceName,
            kidName: record.kidName)
        metadataStore.save(meta)
        setLastServerURL(record.serverURL.absoluteString)
    }

    public func update(kidName: String, deviceName: String) {
        guard var current = load() else { return }
        current.kidName = kidName
        current.deviceName = deviceName
        save(current)
    }

    /// Deletes the active pairing and keeps the server URL as default for the next pairing.
    public func clear() {
        if let current = load() {
            setLastServerURL(current.serverURL.absoluteString)
        }
        metadataStore.delete()
        deleteToken()
    }

    public var lastServerURL: String? {
        lastServerStore.load()?.url
    }

    public func setLastServerURL(_ value: String?) {
        if let value, !value.isEmpty {
            lastServerStore.save(LastServer(url: value))
        } else {
            lastServerStore.delete()
        }
    }

    // MARK: Token storage

    private func readToken() -> String? {
        if container.useFileTokenStorage {
            return (try? String(contentsOf: container.tokenFileURL, encoding: .utf8)).flatMap {
                $0.isEmpty ? nil : $0
            }
        }
        var q = keychainQuery
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let data = out as? Data else {
            return nil
        }
        return String(data: data, encoding: .utf8)
    }

    private func writeToken(_ token: String) {
        if container.useFileTokenStorage {
            let fm = FileManager.default
            try? fm.createDirectory(
                at: container.tokenFileURL.deletingLastPathComponent(), withIntermediateDirectories: true)
            fm.createFile(
                atPath: container.tokenFileURL.path, contents: Data(token.utf8), attributes: [.posixPermissions: 0o600])
            return
        }
        deleteToken()
        var q = keychainQuery
        q[kSecValueData as String] = Data(token.utf8)
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let status = SecItemAdd(q as CFDictionary, nil)
        if status != errSecSuccess {
            Log.error("keychain add failed: \(status)")
        }
    }

    private func deleteToken() {
        if container.useFileTokenStorage {
            try? FileManager.default.removeItem(at: container.tokenFileURL)
            return
        }
        SecItemDelete(keychainQuery as CFDictionary)
    }

    private var keychainQuery: [String: Any] {
        var q: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: container.keychainService,
            kSecAttrAccount as String: Self.account,
        ]
        if let accessGroup = container.keychainAccessGroup, !accessGroup.isEmpty {
            q[kSecAttrAccessGroup as String] = accessGroup
        }
        return q
    }
}
