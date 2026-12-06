// Safari MV3 background entry (iPadOS 17+): wires native messaging and Safari-safe listeners.
import { ext, parseSafariVersion, sendNativeMessage } from "../shared/browser";
import { NATIVE_APP_ID, NativeBridgeConnection } from "./native-connection";
import { startRuntime } from "./runtime";

const WINDOW_TYPES = ["normal", "popup"] as chrome.windows.WindowType[];

startRuntime({
  windowTypes: WINDOW_TYPES,
  keepalivePeriodMinutes: 1,
  loadMode: async () => {
    const { everPaired } = (await ext.storage.local.get("everPaired")) as { everPaired?: boolean };
    return { failClosed: !!everPaired };
  },
  loadBrowserVersion: async () => parseSafariVersion(navigator.userAgent),
  createTransport: (hooks, getHelloMeta, heartbeat) =>
    new NativeBridgeConnection(
      {
        sendNative: (msg) => sendNativeMessage(NATIVE_APP_ID, msg),
        hello: (id) => {
          const meta = getHelloMeta();
          return {
            type: "hello",
            id,
            token: "",
            protocol: 1,
            extension_version: meta.extensionVersion,
            instance_id: meta.instanceId,
            chrome_version: meta.browserVersion,
          };
        },
        ...hooks,
      },
      heartbeat,
    ),
  addFocusListener: (listener) => {
    ext.windows?.onFocusChanged?.addListener(listener);
  },
});
