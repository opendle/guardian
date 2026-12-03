import Foundation
import PCKit
import Security

struct Pairing: Codable, Equatable {
    var serverURL: URL
    var deviceID: String
    var deviceName: String
    var kidName: String
    var token: String
}

/// Pairing: server URL and names in UserDefaults, device token in the Keychain.
enum PairingStore {
    private static let defaultsKey = "pairing"
    private static var service: String { AppEnvironment.current.bundleID }
    private static let account = "device_token"

    private struct Stored: Codable {
        var serverURL: URL
        var deviceID: String
        var deviceName: String
        var kidName: String
    }

    static func load() -> Pairing? {
        guard let data = UserDefaults.standard.data(forKey: defaultsKey),
            let s = try? JSONDecoder().decode(Stored.self, from: data),
            let token = readToken()
        else { return nil }
        return Pairing(
            serverURL: s.serverURL, deviceID: s.deviceID, deviceName: s.deviceName, kidName: s.kidName, token: token)
    }

    static func save(_ p: Pairing) {
        writeToken(p.token)
        let s = Stored(serverURL: p.serverURL, deviceID: p.deviceID, deviceName: p.deviceName, kidName: p.kidName)
        UserDefaults.standard.set(try? JSONEncoder().encode(s), forKey: defaultsKey)
    }

    static func update(kidName: String, deviceName: String) {
        guard var p = load() else { return }
        p.kidName = kidName
        p.deviceName = deviceName
        save(p)
    }

    /// Keeps the server URL as the default for the next pairing.
    static func clear() {
        if let p = load() { lastServerURL = p.serverURL.absoluteString }
        UserDefaults.standard.removeObject(forKey: defaultsKey)
        deleteToken()
    }

    static var lastServerURL: String? {
        get { UserDefaults.standard.string(forKey: "last_server_url") }
        set { UserDefaults.standard.set(newValue, forKey: "last_server_url") }
    }

    // MARK: Token storage

    #if DEBUG
        // Dev builds are signed ad hoc: each build has a new signature, so the Keychain would ask
        // for access after every build. They keep the token in a 0600 file in Application Support.
        private static var tokenFile: URL { AppEnvironment.current.file("device-token") }

        private static func readToken() -> String? {
            (try? String(contentsOf: tokenFile, encoding: .utf8)).flatMap { $0.isEmpty ? nil : $0 }
        }

        private static func writeToken(_ token: String) {
            let fm = FileManager.default
            try? fm.createDirectory(at: tokenFile.deletingLastPathComponent(), withIntermediateDirectories: true)
            fm.createFile(atPath: tokenFile.path, contents: Data(token.utf8), attributes: [.posixPermissions: 0o600])
        }

        private static func deleteToken() { try? FileManager.default.removeItem(at: tokenFile) }
    #else

        private static var query: [String: Any] {
            [
                kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                kSecAttrAccount as String: account,
            ]
        }

        private static func readToken() -> String? {
            var q = query
            q[kSecReturnData as String] = true
            q[kSecMatchLimit as String] = kSecMatchLimitOne
            var out: CFTypeRef?
            guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let data = out as? Data else {
                return nil
            }
            return String(data: data, encoding: .utf8)
        }

        private static func writeToken(_ token: String) {
            deleteToken()
            var q = query
            q[kSecValueData as String] = Data(token.utf8)
            q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            let status = SecItemAdd(q as CFDictionary, nil)
            if status != errSecSuccess { Log.error("keychain add failed: \(status)") }
        }

        private static func deleteToken() { SecItemDelete(query as CFDictionary) }
    #endif
}
