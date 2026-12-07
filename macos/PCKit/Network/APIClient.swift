import Foundation

public enum APIError: Error, Sendable, Equatable {
    /// 401 `device_unknown` / `device_revoked`: delete the token and show pairing.
    case unpaired(code: String)
    case http(status: Int, code: String?, message: String?, retryAfter: TimeInterval?)
    case transport(String)
    case decoding(String)

    public var isRetryable: Bool {
        switch self {
        case .unpaired: false
        case .http(let s, _, _, _): s == 400 || s == 404 || s == 429 || s >= 500
        case .transport, .decoding: true
        }
    }
}

/// Server calls of the device protocol. A protocol so tests can stub it.
public protocol DeviceAPI: Sendable {
    func check(_ req: CheckRequest, timeout: TimeInterval) async throws -> CheckResponse
}

public struct APIClient: DeviceAPI {
    public let serverURL: URL
    public let token: String?
    public let userAgent: String
    let session: URLSession

    public init(serverURL: URL, token: String?, userAgent: String, session: URLSession = .shared) {
        self.serverURL = serverURL
        self.token = token
        self.userAgent = userAgent
        self.session = session
    }

    public static func userAgent(clientVersion: String) -> String {
        let v = ProcessInfo.processInfo.operatingSystemVersion
        #if os(iOS)
            let os = "iPadOS"
        #else
            let os = "macOS"
        #endif
        return "ParentalControl/\(clientVersion) (\(os) \(v.majorVersion).\(v.minorVersion).\(v.patchVersion))"
    }

    public func url(_ path: String) -> URL {
        URL(string: serverURL.absoluteString + "/api/device/v1" + path)!
    }

    public func request(_ method: String, _ path: String, timeout: TimeInterval = 30) -> URLRequest {
        var r = URLRequest(url: url(path), timeoutInterval: timeout)
        r.httpMethod = method
        r.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        r.setValue("application/json", forHTTPHeaderField: "Accept")
        if let token { r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        return r
    }

    @discardableResult
    func raw(_ method: String, _ path: String, body: (some Encodable)?, timeout: TimeInterval) async throws -> Data {
        var r = request(method, path, timeout: timeout)
        if let body {
            r.httpBody = try JSONCoding.encoder.encode(body)
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: r)
        } catch {
            throw APIError.transport(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else { throw APIError.transport("no HTTP response") }
        guard (200..<300).contains(http.statusCode) else {
            let err = try? JSONCoding.decoder.decode(ErrorBody.self, from: data)
            if http.statusCode == 401, let code = err?.error.code, ["device_unknown", "device_revoked"].contains(code) {
                throw APIError.unpaired(code: code)
            }
            throw APIError.http(
                status: http.statusCode, code: err?.error.code, message: err?.error.message,
                retryAfter: http.value(forHTTPHeaderField: "Retry-After").flatMap(TimeInterval.init))
        }
        return data
    }

    func call<Res: Decodable>(
        _ method: String, _ path: String, body: (some Encodable)?, timeout: TimeInterval = 30
    ) async throws -> Res {
        let data = try await raw(method, path, body: body, timeout: timeout)
        do {
            return try JSONCoding.decoder.decode(Res.self, from: data)
        } catch {
            throw APIError.decoding("\(path): \(error)")
        }
    }

    private struct NoBody: Encodable {}
    private static let none: NoBody? = nil

    // MARK: Routes

    public func pair(_ req: PairRequest) async throws -> PairResponse {
        try await call("POST", "/pair", body: req)
    }

    public func config() async throws -> DeviceConfig {
        try await call("GET", "/config", body: Self.none)
    }

    public func check(_ req: CheckRequest, timeout: TimeInterval) async throws -> CheckResponse {
        try await call("POST", "/check", body: req, timeout: timeout)
    }

    public func usage(_ req: UsageRequest) async throws -> AcceptedResponse {
        try await call("POST", "/usage", body: req)
    }

    public func events(_ req: EventsRequest, timeout: TimeInterval = 30) async throws -> AcceptedResponse {
        try await call("POST", "/events", body: req, timeout: timeout)
    }

    public func unlock(_ req: UnlockRequest) async throws -> UnlockResponse {
        try await call("POST", "/unlock", body: req)
    }

    public func heartbeat(_ req: HeartbeatRequest) async throws -> HeartbeatResponse {
        try await call("POST", "/heartbeat", body: req)
    }

    public func challengeResponse(_ req: ChallengeResponseRequest) async throws {
        try await raw("POST", "/challenge-responses", body: req, timeout: 30)
    }

    public func createAccessRequest(_ req: AccessRequestCreate) async throws -> AccessRequestCreated {
        try await call("POST", "/access-requests", body: req)
    }

    public func accessRequest(_ id: String) async throws -> AccessRequestStatus {
        try await call("GET", "/access-requests/\(id)", body: Self.none)
    }

    public func respondToMessage(_ id: String, _ req: MessageRespondRequest) async throws -> MessageRespondResponse {
        try await call("POST", "/messages/\(id)/respond", body: req)
    }

    public func uploadAppIcon(bundleID: String, png: Data) async throws {
        guard let encoded = bundleID.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) else { return }
        var r = URLRequest(url: url("/icons/\(encoded)"))
        r.httpMethod = "PUT"
        r.timeoutInterval = 15
        r.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        if let token { r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        r.httpBody = png
        r.setValue("image/png", forHTTPHeaderField: "Content-Type")
        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await session.data(for: r)
        } catch {
            throw APIError.transport(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else { throw APIError.transport("no HTTP response") }
        guard (200..<300).contains(http.statusCode) else {
            let err = try? JSONCoding.decoder.decode(ErrorBody.self, from: data)
            throw APIError.http(
                status: http.statusCode, code: err?.error.code, message: err?.error.message, retryAfter: nil)
        }
    }
}
