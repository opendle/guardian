// Service worker: wires Chrome events, the Mac app connection and the Core state machine.
import { encodeJson } from "../shared/b64";
import { isWebUrl } from "../shared/canonical";
import {
  requestKey,
  type AccessRequestResult,
  type BlockPayload,
  type Guard,
  type ToBackground,
  type ToContent,
} from "../shared/messages";
import { isNewerVersion, type AppToExt, type ExtToApp } from "../shared/protocol";
import { Connection, type AppConfig } from "./connection";
import { Core, WINDOW_NONE, type TabSnapshot } from "./core";
import { resolveInstallMode, type InstallMode } from "./install";

const VERSION = chrome.runtime.getManifest().version;
const OFFLINE_AFTER_MS = 15_000;
/** Installed web apps and --app windows are type "app". The default filter may leave them out. */
const WINDOW_TYPES = ["normal", "popup", "app"] as chrome.windows.WindowType[];
const RELOAD_GUARD_MS = 60_000;

let instanceId = "";
let chromeVersion = "";
let managed = false;
let failClosed = false;
let needsInject = false;

async function loadInstallMode(): Promise<InstallMode | null> {
  const self = await chrome.management.getSelf().catch(() => null);
  let devConfig: AppConfig | null = null;
  if (self?.installType === "development") {
    const res = await fetch(chrome.runtime.getURL("config.json"), { cache: "no-store" }).catch(() => null);
    if (res?.ok) {
      const c = (await res.json()) as AppConfig;
      if (typeof c.port === "number" && typeof c.token === "string") devConfig = c;
    }
  }
  const { everPaired } = (await chrome.storage.local.get("everPaired")) as { everPaired?: boolean };
  return resolveInstallMode(self?.installType, devConfig, !!everPaired);
}

function sendToTab(tabId: number, msg: ToContent, frameId?: number): Promise<unknown> {
  const opts = frameId === undefined ? {} : { frameId };
  return chrome.tabs.sendMessage(tabId, msg, opts).catch(() => undefined);
}

function blockedUrl(payload: BlockPayload): string {
  return chrome.runtime.getURL(`blocked.html#${encodeJson(payload)}`);
}

const conn = new Connection(
  {
    loadConfig: async () => (await loadInstallMode())?.config ?? null,
    hello: (id, token) => ({
      type: "hello",
      id,
      token,
      protocol: 1,
      extension_version: VERSION,
      instance_id: instanceId,
      chrome_version: chromeVersion,
    }),
    onReady: (ack) => {
      if (ack.paired && !failClosed) {
        failClosed = true;
        void chrome.storage.local.set({ everPaired: true });
      }
      if (needsInject) {
        needsInject = false;
        void injectIntoOpenTabs();
      }
      markConnected();
      core.onConnected(ack.paired, ack.timing?.pending_ui_delay_ms);
      if (isNewerVersion(ack.extension_version, VERSION)) void reload(ack.extension_version);
    },
    onClosed: () => {
      core.onDisconnected();
      if (failClosed) void markDisconnected();
    },
    onMessage: (msg) => onAppMessage(msg),
  },
  (): ExtToApp => ({ type: "heartbeat", window_focused: core.windowFocused() }),
);

const core = new Core(
  {
    now: () => Date.now(),
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
    send: (m) => conn.send(m),
    nextId: () => conn.nextId(),
    showGuard: async (tabId, guard: Guard) => (await sendToTab(tabId, { type: "guard", guard })) === true,
    showNotice: (tabId, text: string) => void sendToTab(tabId, { type: "notice", text }, 0),
    openBlockPage: (tabId, p) => {
      void (async () => {
        // Replacing the history entry keeps "Go back" simple. Needs a content script.
        const ok =
          (await sendToTab(tabId, { type: "redirect", url: blockedUrl({ ...p, replaced: true }) }, 0)) === true;
        if (!ok) await chrome.tabs.update(tabId, { url: blockedUrl({ ...p, replaced: false }) }).catch(() => undefined);
      })();
    },
    requestRefresh: (tabId) => void sendToTab(tabId, { type: "refresh" }, 0),
    saveAccepted: (entries) => void chrome.storage.session.set({ accepted: entries }),
  },
  chrome.runtime.getURL(""),
);

function onAppMessage(msg: AppToExt): void {
  switch (msg.type) {
    case "decision":
      core.onDecision(msg);
      break;
    case "error":
      if (msg.reply_to) core.onCheckError(msg.reply_to);
      break;
    case "recheck":
      core.onRecheck(msg);
      break;
    case "reload":
      void reload(msg.extension_version);
      break;
    case "request_resolved":
      void chrome.storage.session.set({ [requestKey(msg.request_id)]: msg.status });
      break;
    default:
      break;
  }
}

async function reload(target: string): Promise<void> {
  // Guard against a reload loop when the files on disk are not updated yet.
  const { lastReload } = (await chrome.storage.local.get("lastReload")) as {
    lastReload?: { version: string; at: number };
  };
  if (lastReload?.version === target && Date.now() - lastReload.at < RELOAD_GUARD_MS) return;
  await chrome.storage.local.set({ lastReload: { version: target, at: Date.now() } });
  // A packed extension does not read files from disk: ask Chrome for the update instead.
  if ((await chrome.management.getSelf()).installType === "development") chrome.runtime.reload();
  else void chrome.runtime.requestUpdateCheck().catch(() => undefined);
}

// Apply a downloaded update at once (default: on the next idle restart).
chrome.runtime.onUpdateAvailable.addListener(() => chrome.runtime.reload());

// ---- Fail-closed timer (survives service worker restarts) ----

let offlineTimer: ReturnType<typeof setTimeout> | undefined;

async function markDisconnected(): Promise<void> {
  const { disconnectedSince } = (await chrome.storage.session.get("disconnectedSince")) as {
    disconnectedSince?: number;
  };
  if (conn.isReady()) return;
  const since = disconnectedSince ?? Date.now();
  if (disconnectedSince === undefined) await chrome.storage.session.set({ disconnectedSince: since });
  clearTimeout(offlineTimer);
  const wait = since + OFFLINE_AFTER_MS - Date.now();
  if (wait <= 0) core.setOffline(true);
  else offlineTimer = setTimeout(() => !conn.isReady() && core.setOffline(true), wait);
}

function markConnected(): void {
  clearTimeout(offlineTimer);
  void chrome.storage.session.remove("disconnectedSince");
  core.setOffline(false);
}

// ---- Init ----

function snapshot(t: chrome.tabs.Tab): TabSnapshot | null {
  if (t.id === undefined || t.id < 0) return null;
  return {
    id: t.id,
    windowId: t.windowId,
    url: t.url,
    title: t.title,
    audible: t.audible,
    muted: t.mutedInfo?.muted,
    active: t.active,
  };
}

async function loadInstanceId(): Promise<string> {
  const { instanceId: id } = (await chrome.storage.local.get("instanceId")) as { instanceId?: string };
  if (id) return id;
  const fresh = crypto.randomUUID();
  await chrome.storage.local.set({ instanceId: fresh });
  return fresh;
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

const initialized = (async () => {
  const mode = await loadInstallMode();
  // Unpacked install without config.json: stay idle.
  if (!mode) {
    await chrome.alarms.clear("keepalive").catch(() => undefined);
    return;
  }
  managed = true;
  failClosed = mode.failClosed;
  chrome.alarms.create("keepalive", { periodInMinutes: 0.5 });
  const [tabs, win, stored] = await Promise.all([
    chrome.tabs.query({}),
    chrome.windows.getLastFocused({ windowTypes: WINDOW_TYPES }).catch(() => null),
    chrome.storage.session.get("accepted") as Promise<{ accepted?: [string, number][] }>,
  ]);
  [instanceId, chromeVersion] = await Promise.all([loadInstanceId(), loadChromeVersion()]);
  const focused = win?.focused && win.id !== undefined ? win.id : WINDOW_NONE;
  core.init(
    tabs.map(snapshot).filter((s): s is TabSnapshot => !!s),
    focused,
    stored.accepted ?? [],
  );
  if (failClosed) await markDisconnected();
  void conn.start();
})();

// ---- Chrome events (registered synchronously, as MV3 requires) ----

chrome.windows.onFocusChanged.addListener(
  (windowId) => void initialized.then(() => managed && core.onFocus(windowId)),
  {
    windowTypes: WINDOW_TYPES,
  },
);
chrome.tabs.onActivated.addListener(
  ({ tabId, windowId }) => void initialized.then(() => managed && core.onActivated(tabId, windowId)),
);
chrome.tabs.onUpdated.addListener((_id, change, tab) => {
  void initialized.then(() => {
    if (!managed) return;
    const s = snapshot(tab);
    if (s) core.onUpdated(s);
    if (change.url && isWebUrl(change.url) && tab.id !== undefined) void sendToTab(tab.id, { type: "refresh" }, 0);
  });
});
chrome.tabs.onRemoved.addListener((tabId) => void initialized.then(() => managed && core.onRemoved(tabId)));
chrome.tabs.onReplaced.addListener((added, removed) => {
  void initialized.then(async () => {
    if (!managed) return;
    core.onRemoved(removed);
    const s = snapshot(await chrome.tabs.get(added));
    if (s) core.onUpdated(s);
  });
});

chrome.alarms.onAlarm.addListener(
  () =>
    void initialized.then(() => {
      if (managed) void conn.start();
    }),
);

chrome.runtime.onInstalled.addListener(
  () =>
    void initialized.then(() => {
      if (!managed) return;
      if (failClosed) void injectIntoOpenTabs();
      else needsInject = true;
    }),
);

/** Open tabs do not get content scripts after install or reload. */
async function injectIntoOpenTabs(): Promise<void> {
  const tabs = await chrome.tabs.query({ url: ["http://*/*", "https://*/*"] });
  for (const t of tabs) {
    if (t.id === undefined) continue;
    const target = { tabId: t.id, allFrames: true };
    if (/^https:\/\/(www\.|m\.)?youtube\.com\//.test(t.url ?? "")) {
      void chrome.scripting
        .executeScript({ target: { tabId: t.id }, files: ["youtube-main.js"], world: "MAIN" })
        .catch(() => undefined);
    }
    void chrome.scripting.executeScript({ target, files: ["content.js"] }).catch(() => undefined);
  }
}

chrome.runtime.onMessage.addListener((msg: ToBackground, sender, sendResponse) => {
  void initialized.then(() => handle(msg, sender)).then(sendResponse, () => sendResponse(undefined));
  return true;
});

const OWN_PAGES = chrome.runtime.getURL("");
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

async function handle(msg: ToBackground, sender: chrome.runtime.MessageSender): Promise<unknown> {
  if (!managed) return msg.type === "guard?" ? { mode: "none" } : undefined;
  const tab = sender.tab;
  if (!tab?.id) return undefined;
  // Block page messages come only from the extension's own pages, not from content scripts.
  const fromOwnPage = sender.url?.startsWith(OWN_PAGES) ?? false;
  if ((msg.type === "access_request" || msg.type === "block_choice") && !fromOwnPage) return undefined;
  switch (msg.type) {
    case "page":
      if (sender.frameId === 0) core.onPage(tab.id, tab.windowId, msg.info, msg.media_playing, msg.visible);
      return true;
    case "media":
      core.onMedia(tab.id, msg.playing, msg.visible);
      return true;
    case "guard?":
      return core.guardFor(tab.id);
    case "challenge_choice":
      core.onChallengeChoice(tab.id, msg.choice);
      return true;
    case "block_choice":
      core.onBlockPageChoice(tab.id, msg.payload, msg.choice);
      return true;
    case "close_tab":
      await chrome.tabs.remove(tab.id);
      return true;
    case "access_request":
      return accessRequest(tab.id, msg.payload, msg.request_id, msg.message);
  }
}

async function accessRequest(
  tabId: number,
  p: BlockPayload,
  requestId: string,
  message?: string,
): Promise<AccessRequestResult> {
  const req: ExtToApp & { id: string } = {
    type: "access_request",
    id: conn.nextId(),
    tab_id: tabId,
    request_id: UUID.test(requestId) ? requestId : crypto.randomUUID(),
    subject: p.subject,
  };
  if (p.check_id) req.check_id = p.check_id;
  if (message) req.message = message.slice(0, 300);
  try {
    const ack = await conn.request(req);
    if (ack.type !== "access_request_ack") return { ok: false };
    await chrome.storage.session.set({ [requestKey(ack.request_id)]: ack.status });
    return { ok: true, request_id: ack.request_id, status: ack.status, expires_at: ack.expires_at };
  } catch {
    return { ok: false };
  }
}
