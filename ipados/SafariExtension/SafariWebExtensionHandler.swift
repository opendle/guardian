import Foundation
import GuardianShared
import SafariServices

private final class ExtensionContextBox: @unchecked Sendable {
    let context: NSExtensionContext
    init(_ context: NSExtensionContext) { self.context = context }
}

/// Bridges Safari Web Extension `sendNativeMessage` calls to `SafariRuntime`.
public final class SafariWebExtensionHandler: NSObject, NSExtensionRequestHandling {
    public func beginRequest(with context: NSExtensionContext) {
        let request = context.inputItems.first as? NSExtensionItem
        let rawMessage = request?.userInfo?[SFExtensionMessageKey]
        let payloadData: Data?
        if let rawMessage, JSONSerialization.isValidJSONObject(rawMessage) {
            payloadData = try? JSONSerialization.data(withJSONObject: rawMessage)
        } else {
            payloadData = nil
        }

        let box = ExtensionContextBox(context)
        Task { @MainActor in
            let replyData = await SafariRuntime.shared.handleNativeMessageData(payloadData)
            let replyObject =
                (try? JSONSerialization.jsonObject(with: replyData)) as? [String: Any] ?? ["events": []]
            let response = NSExtensionItem()
            response.userInfo = [SFExtensionMessageKey: replyObject]
            box.context.completeRequest(returningItems: [response], completionHandler: nil)
        }
    }
}
