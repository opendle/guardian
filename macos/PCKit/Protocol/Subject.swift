import Foundation

/// What is on screen (device protocol > Subject). Stores all fields, so fields from the
/// extension that this app does not know reach the server unchanged.
public struct Subject: Codable, Sendable, Hashable {
    public enum Kind: String, Sendable { case app, web }

    public var fields: [String: JSONValue]

    public init(fields: [String: JSONValue]) { self.fields = fields }

    /// - Parameters:
    ///   - isBrowser: the app can open `https:` URLs (sent only when true).
    ///   - process: a watched terminal command that runs in this terminal app.
    public static func app(
        bundleID: String, name: String, windowTitle: String? = nil, isBrowser: Bool = false,
        process: WatchedProcess? = nil
    ) -> Subject {
        var f: [String: JSONValue] = ["kind": "app", "bundle_id": .string(bundleID), "app_name": .string(name)]
        if let windowTitle, !windowTitle.isEmpty { f["window_title"] = .string(windowTitle) }
        if isBrowser { f["is_browser"] = true }
        if let process {
            f["process"] = .string(process.name)
            f["process_name"] = .string(process.label)
        }
        return Subject(fields: f)
    }

    public static func web(url: String, title: String, meta: JSONValue = ["site": nil]) -> Subject {
        Subject(fields: ["kind": "web", "url": .string(url), "title": .string(title), "meta": meta])
    }

    public init(from decoder: Decoder) throws {
        let value = try JSONValue(from: decoder)
        guard let o = value.objectValue, let k = o["kind"]?.stringValue, Kind(rawValue: k) != nil else {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "Bad subject"))
        }
        fields = o
    }

    public func encode(to encoder: Encoder) throws { try JSONValue.object(fields).encode(to: encoder) }

    public var kind: Kind { Kind(rawValue: fields["kind"]?.stringValue ?? "") ?? .app }
    public var bundleID: String? { fields["bundle_id"]?.stringValue }
    public var appName: String? { fields["app_name"]?.stringValue }
    public var process: String? { fields["process"]?.stringValue }
    public var processName: String? { fields["process_name"]?.stringValue }
    public var url: String? { fields["url"]?.stringValue }
    public var title: String? { fields["title"]?.stringValue }
    public var windowTitle: String? { fields["window_title"]?.stringValue }

    /// Cache and log key: `app:<bundle_id>`, `app:<bundle_id>/<process>` or `web:<url>`.
    public var key: String {
        switch kind {
        case .app:
            if let process, !process.isEmpty {
                "app:\(bundleID ?? "")/\(process.lowercased())"
            } else {
                "app:\(bundleID ?? "")"
            }
        case .web: "web:\(url ?? "")"
        }
    }

    public var displayName: String { processName ?? process ?? appName ?? title ?? url ?? bundleID ?? "" }
}
