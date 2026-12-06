import Foundation
import PCKit

/// Capabilities supported by this iPad build. Option B adds native app shields and APNs push.
public enum ProtectionCapability: String, Codable, Sendable, CaseIterable, Hashable {
    case safariWeb = "safari_web"
    case nativeAppShields = "native_app_shields"
    case apnsPush = "apns_push"
}

/// Binding between a Guardian rule group and an opaque FamilyControls selection (Option B seam).
public struct AppShieldBinding: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var groupID: String
    public var label: String
    public var opaqueSelectionData: Data?
    public var updatedAt: Date

    enum CodingKeys: String, CodingKey {
        case id
        case groupID = "group_id"
        case label
        case opaqueSelectionData = "opaque_selection_data"
        case updatedAt = "updated_at"
    }

    public init(
        id: String, groupID: String, label: String, opaqueSelectionData: Data? = nil, updatedAt: Date = Date()
    ) {
        self.id = id
        self.groupID = groupID
        self.label = label
        self.opaqueSelectionData = opaqueSelectionData
        self.updatedAt = updatedAt
    }
}

/// Shared policy snapshot read by the app and future ManagedSettings / DeviceActivity / Shield extensions.
public struct ShieldPolicySnapshot: Codable, Sendable, Equatable {
    public var capabilities: Set<ProtectionCapability>
    public var bindings: [AppShieldBinding]
    public var updatedAt: Date

    enum CodingKeys: String, CodingKey {
        case capabilities, bindings
        case updatedAt = "updated_at"
    }

    public init(
        capabilities: Set<ProtectionCapability> = [.safariWeb],
        bindings: [AppShieldBinding] = [],
        updatedAt: Date = Date()
    ) {
        self.capabilities = capabilities
        self.bindings = bindings
        self.updatedAt = updatedAt
    }
}

/// Storage interface for Option B app shield bindings and capabilities.
public protocol ShieldPolicyStore: Sendable {
    func load() -> ShieldPolicySnapshot
    func save(_ snapshot: ShieldPolicySnapshot)
    func upsert(_ binding: AppShieldBinding)
    func remove(id: String)
    func clear()
}

/// File-backed `ShieldPolicyStore` stored in `SharedContainer.shieldPolicyURL`.
public struct FileShieldPolicyStore: ShieldPolicyStore {
    public let container: SharedContainer
    public let notifyOnWrite: Bool
    private let store: JSONFileStore<ShieldPolicySnapshot>

    public init(container: SharedContainer = .shared, notifyOnWrite: Bool = true) {
        self.container = container
        self.notifyOnWrite = notifyOnWrite
        self.store = JSONFileStore(url: container.shieldPolicyURL)
    }

    public func load() -> ShieldPolicySnapshot {
        store.load()
            ?? ShieldPolicySnapshot(capabilities: [.safariWeb], bindings: [], updatedAt: Date(timeIntervalSince1970: 0))
    }

    public func save(_ snapshot: ShieldPolicySnapshot) {
        store.save(snapshot)
        if notifyOnWrite { DarwinNotifier.post(container.stateChangedNotificationName) }
    }

    public func upsert(_ binding: AppShieldBinding) {
        var snapshot = load()
        if let idx = snapshot.bindings.firstIndex(where: { $0.id == binding.id }) {
            snapshot.bindings[idx] = binding
        } else {
            snapshot.bindings.append(binding)
        }
        snapshot.updatedAt = binding.updatedAt
        save(snapshot)
    }

    public func remove(id: String) {
        var snapshot = load()
        snapshot.bindings.removeAll { $0.id == id }
        snapshot.updatedAt = Date()
        save(snapshot)
    }

    public func clear() {
        store.delete()
        if notifyOnWrite { DarwinNotifier.post(container.stateChangedNotificationName) }
    }
}
