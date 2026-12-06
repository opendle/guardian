// Chrome MV3 service worker entry: wires the Mac app WebSocket connection and Chrome-specific hooks.
import { ext } from "../shared/browser";
import { Connection, type AppConfig } from "./connection";
import { WINDOW_NONE } from "./core";
import { resolveInstallMode, type InstallMode } from "./install";
import { startRuntime } from "./runtime";

/** Installed web apps and --app windows are type "app". The default filter may leave them out. */
const WINDOW_TYPES = ["normal", "popup", "app"] as chrome.windows.WindowType[];
const RELOAD_GUARD_MS = 60_000;

async function loadInstallMode(): Promise<InstallMode | null> {
  const self = await ext.management?.getSelf().catch(() => null);
  let devConfig: AppConfig | null = null;
  if (self?.installType === "development") {
    const res = await fetch(ext.runtime.getURL("config.json"), { cache: "no-store" }).catch(() => null);
    if (res?.ok) {
      const c = (await res.json()) as AppConfig;
      if (typeof c.port === "number" && typeof c.token === "string") devConfig = c;
    }
  }
  const { everPaired } = (await ext.storage.local.get("everPaired")) as { everPaired?: boolean };
  return resolveInstallMode(self?.installType, devConfig, !!everPaired);
}

async function loadChromeVersion(): Promise<string> {
  type UAData = {
    getHighEntropyValues(h: string[]): Promise<{ fullVersionList?: { brand: string; version: string }[] }>;
  };
  const uaData = (navigator as Navigator & { userAgentData?: UAData }).userAgentData;
  try {
    const v = await uaData?.getHighEntropyValues(["fullVersionList"]);
    const hit = v?.fullVersionList?.find((b) => /Chrom/.test(b.brand) && !/Not/.test(b.brand));
    if (hit) return hit.version;
  } catch {
    // Fall back to the user agent.
  }
  return /Chrome\/([\d.]+)/.exec(navigator.userAgent)?.[1] ?? "";
}

async function reload(target: string): Promise<void> {
  // Guard against a reload loop when the files on disk are not updated yet.
  const { lastReload } = (await ext.storage.local.get("lastReload")) as {
    lastReload?: { version: string; at: number };
  };
  if (lastReload?.version === target && Date.now() - lastReload.at < RELOAD_GUARD_MS) return;
  await ext.storage.local.set({ lastReload: { version: target, at: Date.now() } });
  // A packed extension does not read files from disk: ask Chrome for the update instead.
  const self = await ext.management?.getSelf().catch(() => null);
  if (self?.installType === "development") ext.runtime.reload();
  else void ext.runtime.requestUpdateCheck?.().catch(() => undefined);
}

// Apply a downloaded update at once (default: on the next idle restart).
ext.runtime.onUpdateAvailable?.addListener(() => ext.runtime.reload());

startRuntime({
  keepalivePeriodMinutes: 0.5,
  loadMode: async () => {
    const mode = await loadInstallMode();
    return mode ? { failClosed: mode.failClosed } : null;
  },
  loadBrowserVersion: loadChromeVersion,
  getFocusedWindow: async () => {
    const win = await ext.windows?.getLastFocused({ windowTypes: WINDOW_TYPES }).catch(() => null);
    return win?.focused && win.id !== undefined ? win.id : WINDOW_NONE;
  },
  createTransport: (hooks, getHelloMeta, heartbeat) =>
    new Connection(
      {
        loadConfig: async () => (await loadInstallMode())?.config ?? null,
        hello: (id, token) => {
          const meta = getHelloMeta();
          return {
            type: "hello",
            id,
            token,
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
    ext.windows.onFocusChanged.addListener(listener, { windowTypes: WINDOW_TYPES });
  },
  onReload: reload,
});
