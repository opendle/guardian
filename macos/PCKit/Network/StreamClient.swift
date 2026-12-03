import Foundation

/// Device SSE stream (`GET /stream`) with reconnect and backoff.
@MainActor
public final class StreamClient {
    public enum Signal: Sendable {
        case connected
        case event(StreamEvent)
        case disconnected
    }

    private let api: APIClient
    private let session: URLSession
    private var task: Task<Void, Never>?
    private var backoff = Backoff.stream
    public var onSignal: ((Signal) -> Void)?

    /// Nothing for this long (the server pings every 25 s) closes the connection.
    public static let silenceTimeout: TimeInterval = 60

    public init(api: APIClient, session: URLSession = .shared) {
        self.api = api
        self.session = session
    }

    public func start() {
        guard task == nil else { return }
        task = Task { [weak self] in await self?.run() }
    }

    public func stop() {
        task?.cancel()
        task = nil
    }

    private func run() async {
        while !Task.isCancelled {
            var request = api.request("GET", "/stream", timeout: Self.silenceTimeout)
            request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
            request.setValue("no-cache", forHTTPHeaderField: "Cache-Control")
            let result = await Self.connect(request, session: session) { [weak self] signal in
                if case .connected = signal { self?.backoff.reset() }
                self?.onSignal?(signal)
            }
            if Task.isCancelled { return }
            onSignal?(.disconnected)
            if case .unpaired = result {
                onSignal?(.event(.unpaired))
                return
            }
            try? await Task.sleep(for: .seconds(backoff.next()))
        }
    }

    private enum Result { case closed, unpaired }

    private nonisolated static func connect(
        _ request: URLRequest, session: URLSession, emit: @escaping @MainActor (Signal) -> Void
    ) async -> Result {
        do {
            let (bytes, response) = try await session.bytes(for: request)
            guard let http = response as? HTTPURLResponse else { return .closed }
            if http.statusCode == 401 {
                var body = Data()
                for try await b in bytes { body.append(b) }
                let code = (try? JSONCoding.decoder.decode(ErrorBody.self, from: body))?.error.code
                return code == "device_unknown" || code == "device_revoked" ? .unpaired : .closed
            }
            guard http.statusCode == 200 else { return .closed }
            await emit(.connected)
            var parser = SSEParser()
            var buffer: [UInt8] = []
            for try await b in bytes {
                buffer.append(b)
                guard b == 0x0A else { continue }
                let events = parser.feed(buffer)
                buffer.removeAll(keepingCapacity: true)
                for e in events {
                    guard let ev = try? StreamEvent(event: e.event, data: Data(e.data.utf8)) else { continue }
                    await emit(.event(ev))
                }
            }
        } catch {
            Log.info("stream closed: \(error.localizedDescription)")
        }
        return .closed
    }
}
