import Foundation

/// Installs the bundled extension into Application Support and writes `config.json`
/// (extension protocol > Install and update).
public struct ExtensionInstaller: Sendable {
    public struct Config: Codable, Sendable, Equatable {
        public var port: Int
        public var token: String
        public var channel: String
    }

    public let bundled: URL?
    public let installDir: URL

    public init(bundled: URL?, installDir: URL) {
        self.bundled = bundled
        self.installDir = installDir
    }

    public static func manifestVersion(_ dir: URL?) -> String? {
        guard let dir, let data = try? Data(contentsOf: dir.appendingPathComponent("manifest.json")),
            let v = try? JSONDecoder().decode(JSONValue.self, from: data)
        else { return nil }
        return v["version"]?.stringValue
    }

    public var bundledVersion: String? { Self.manifestVersion(bundled) }
    public var installedVersion: String? { Self.manifestVersion(installDir) }

    /// Copies the bundled extension when versions differ, then writes `config.json`.
    /// Keeps the token of an existing `config.json`. Returns the token.
    @discardableResult
    public func install(port: Int, channel: String) throws -> String {
        let fm = FileManager.default
        let existing = readConfig()
        if let bundled, let version = bundledVersion, version != installedVersion {
            let parent = installDir.deletingLastPathComponent()
            try fm.createDirectory(at: parent, withIntermediateDirectories: true)
            let tmp = parent.appendingPathComponent(".ChromeExtension-\(UUID().uuidString)")
            try fm.copyItem(at: bundled, to: tmp)
            try? fm.removeItem(at: tmp.appendingPathComponent("config.json"))
            if fm.fileExists(atPath: installDir.path) {
                _ = try fm.replaceItemAt(installDir, withItemAt: tmp)
            } else {
                try fm.moveItem(at: tmp, to: installDir)
            }
            Log.info("extension \(version) installed")
        }
        let token = existing?.token ?? Self.makeToken()
        try fm.createDirectory(at: installDir, withIntermediateDirectories: true)
        let config = Config(port: port, token: token, channel: channel)
        if config != existing {
            let enc = JSONEncoder()
            enc.outputFormatting = [.sortedKeys]
            try enc.encode(config).write(to: installDir.appendingPathComponent("config.json"), options: .atomic)
        }
        return token
    }

    public func readConfig() -> Config? {
        guard let data = try? Data(contentsOf: installDir.appendingPathComponent("config.json")) else { return nil }
        return try? JSONDecoder().decode(Config.self, from: data)
    }

    /// 32 random bytes, base64url without padding.
    public static func makeToken() -> String {
        var g = SystemRandomNumberGenerator()
        let bytes = (0..<32).map { _ in UInt8.random(in: .min ... .max, using: &g) }
        return Data(bytes).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }
}
