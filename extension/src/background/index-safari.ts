// Safari MV3 background entry (iPadOS 17+): wires native messaging and Safari-safe listeners.
import { ext, parseSafariVersion, sendNativeMessage } from "../shared/browser";
import { WINDOW_NONE } from "./core";
import { NATIVE_APP_ID, NativeBridgeConnection } from "./native-connection";
import { startRuntime } from "./runtime";

startRuntime({
  keepalivePeriodMinutes: 1,
  inferFocusFromTabs: true,
  loadMode: async () => {
    const { everPaired } = (await ext.storage.local.get("everPaired")) as { everPaired?: boolean };
    return { failClosed: !!everPaired };
  },
  loadBrowserVersion: async () => parseSafariVersion(navigator.userAgent),
  getFocusedWindow: async () => {
    // Safari on iPadOS rejects Chrome's `windowTypes` filter and may omit `focused`.
    const win = await ext.windows?.getLastFocused().catch(() => null);
    return win?.focused !== false && win?.id !== undefined ? win.id : WINDOW_NONE;
  },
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
