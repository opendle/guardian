import CoreFoundation
import Foundation

/// Cross-process Darwin notification helper for App Group state changes.
public enum DarwinNotifier {
    public static func post(_ name: String) {
        guard let center = CFNotificationCenterGetDarwinNotifyCenter() else { return }
        CFNotificationCenterPostNotification(center, CFNotificationName(name as CFString), nil, nil, true)
    }

    /// Observes one Darwin notification name and invokes `handler` on the main actor.
    public final class Observer: @unchecked Sendable {
        private final class CallbackBox {
            let handler: @MainActor @Sendable () -> Void
            init(_ handler: @escaping @MainActor @Sendable () -> Void) { self.handler = handler }
        }

        private let box: CallbackBox
        private let observerPtr: UnsafeRawPointer

        public init(name: String, handler: @escaping @MainActor @Sendable () -> Void) {
            let box = CallbackBox(handler)
            self.box = box
            self.observerPtr = UnsafeRawPointer(Unmanaged.passUnretained(box).toOpaque())
            guard let center = CFNotificationCenterGetDarwinNotifyCenter() else { return }
            CFNotificationCenterAddObserver(
                center,
                observerPtr,
                { _, observer, _, _, _ in
                    guard let observer else { return }
                    let cb = Unmanaged<CallbackBox>.fromOpaque(observer).takeUnretainedValue()
                    let handler = cb.handler
                    DispatchQueue.main.async {
                        MainActor.assumeIsolated { handler() }
                    }
                },
                name as CFString,
                nil,
                .deliverImmediately)
        }

        deinit {
            if let center = CFNotificationCenterGetDarwinNotifyCenter() {
                CFNotificationCenterRemoveObserver(center, observerPtr, nil, nil)
            }
        }
    }
}
