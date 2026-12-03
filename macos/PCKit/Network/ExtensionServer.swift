import Foundation
import Network

/// Localhost WebSocket server for the Chrome extension (extension protocol > Transport).
/// State lives on `queue`; events reach the main actor in order.
public final class ExtensionServer: @unchecked Sendable {
    public enum Event: Sendable {
        case opened(UUID)
        case message(UUID, Data)
        case closed(UUID)
    }

    public enum OriginPolicy: Sendable {
        /// Only `chrome-extension://<id>`.
        case exact(String)
        /// Only these `chrome-extension://<id>` origins.
        case oneOf([String])
        /// Any `chrome-extension://` origin (dev builds).
        case anyExtension

        func allows(_ origin: String?) -> Bool {
            guard let origin else { return false }
            switch self {
            case .exact(let o): return origin == o
            case .oneOf(let list): return list.contains(origin)
            case .anyExtension: return origin.hasPrefix("chrome-extension://")
            }
        }
    }

    private let queue = DispatchQueue(label: "io.github.tubededentifrice.ParentalControl.ext")
    private let policy: OriginPolicy
    private var listener: NWListener?
    private var connections: [UUID: NWConnection] = [:]
    private var talked: Set<UUID> = []
    private let onEvent: @MainActor @Sendable (Event) -> Void
    private let firstMessageTimeout: TimeInterval

    /// - Parameter firstMessageTimeout: closes connections that send nothing for this long. A rejected
    ///   upgrade gets HTTP 400 but Network.framework keeps the TCP connection open; this closes it.
    public init(
        policy: OriginPolicy, firstMessageTimeout: TimeInterval = 5,
        onEvent: @escaping @MainActor @Sendable (Event) -> Void
    ) {
        self.policy = policy
        self.firstMessageTimeout = firstMessageTimeout
        self.onEvent = onEvent
    }

    /// Starts listening on 127.0.0.1. Port 0 picks a free port. Returns the bound port.
    public func start(port: UInt16) async throws -> UInt16 {
        let ws = NWProtocolWebSocket.Options()
        ws.autoReplyPing = true
        ws.maximumMessageSize = 4 << 20
        let policy = self.policy
        ws.setClientRequestHandler(queue) { _, headers in
            let origin = headers.first { $0.name.lowercased() == "origin" }?.value
            let ok = policy.allows(origin)
            if !ok { Log.info("extension socket: rejected origin \(origin ?? "none")") }
            return NWProtocolWebSocket.Response(
                status: ok ? .accept : .reject, subprotocol: nil, additionalHeaders: nil)
        }
        let params = NWParameters.tcp
        params.defaultProtocolStack.applicationProtocols.insert(ws, at: 0)
        params.allowLocalEndpointReuse = true
        params.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: NWEndpoint.Port(rawValue: port) ?? .any)
        let listener = try NWListener(using: params)
        listener.newConnectionHandler = { [weak self] c in self?.accept(c) }
        self.listener = listener

        return try await withCheckedThrowingContinuation { (cont: CheckedContinuation<UInt16, Error>) in
            let resumed = Once()
            listener.stateUpdateHandler = { state in
                switch state {
                case .ready:
                    resumed.run { cont.resume(returning: listener.port?.rawValue ?? port) }
                case .failed(let e):
                    Log.error("extension socket failed: \(e)")
                    listener.cancel()
                    resumed.run { cont.resume(throwing: e) }
                case .cancelled:
                    resumed.run { cont.resume(throwing: CancellationError()) }
                default: break
                }
            }
            listener.start(queue: queue)
        }
    }

    public func stop() {
        queue.async {
            self.listener?.cancel()
            self.listener = nil
            for c in self.connections.values { c.cancel() }
            self.connections = [:]
        }
    }

    public func send(_ data: Data, to id: UUID) {
        queue.async {
            guard let c = self.connections[id] else { return }
            let meta = NWProtocolWebSocket.Metadata(opcode: .text)
            let ctx = NWConnection.ContentContext(identifier: "text", metadata: [meta])
            c.send(content: data, contentContext: ctx, isComplete: true, completion: .idempotent)
        }
    }

    public func close(_ id: UUID, code: UInt16) {
        queue.async {
            guard let c = self.connections[id] else { return }
            let meta = NWProtocolWebSocket.Metadata(opcode: .close)
            meta.closeCode = .privateCode(code)
            let ctx = NWConnection.ContentContext(identifier: "close", metadata: [meta])
            c.send(
                content: nil, contentContext: ctx, isComplete: true, completion: .contentProcessed { _ in c.cancel() })
        }
    }

    private func accept(_ c: NWConnection) {
        let id = UUID()
        connections[id] = c
        c.stateUpdateHandler = { [weak self] state in
            switch state {
            case .ready: self?.emit(.opened(id))
            case .failed, .cancelled: self?.drop(id)
            default: break
            }
        }
        c.start(queue: queue)
        receive(c, id)
        queue.asyncAfter(deadline: .now() + firstMessageTimeout) { [weak self, weak c] in
            guard let self, let c, !self.talked.contains(id) else { return }
            c.cancel()
        }
    }

    private func receive(_ c: NWConnection, _ id: UUID) {
        c.receiveMessage { [weak self] data, context, _, error in
            guard let self else { return }
            if error != nil {
                c.cancel()
                return
            }
            let meta =
                context?.protocolMetadata(definition: NWProtocolWebSocket.definition) as? NWProtocolWebSocket.Metadata
            if meta?.opcode == .close {
                c.cancel()
                return
            }
            if let data, !data.isEmpty, meta?.opcode == .text || meta?.opcode == .binary {
                self.talked.insert(id)
                self.emit(.message(id, data))
            }
            self.receive(c, id)
        }
    }

    private func drop(_ id: UUID) {
        talked.remove(id)
        guard connections.removeValue(forKey: id) != nil else { return }
        emit(.closed(id))
    }

    private func emit(_ e: Event) {
        let handler = onEvent
        DispatchQueue.main.async { MainActor.assumeIsolated { handler(e) } }
    }
}

/// Runs a block at most once (continuation guards).
final class Once: @unchecked Sendable {
    private let lock = NSLock()
    private var done = false
    func run(_ f: () -> Void) {
        lock.lock()
        defer { lock.unlock() }
        guard !done else { return }
        done = true
        f()
    }
}
