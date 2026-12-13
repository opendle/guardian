// Shared MV3 background runtime: wires browser events, transport, fail-closed timer, and Core state machine.
import { encodeJson } from "../shared/b64";
import { ext, sendToTab, sessionArea } from "../shared/browser";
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
import { Core, WINDOW_NONE, type TabSnapshot } from "./core";
import type { Transport, TransportHooks } from "./transport";

const OFFLINE_AFTER_MS = 15_000;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export interface RuntimeMode {
  failClosed: boolean;
}

export interface HelloMeta {
  extensionVersion: string;
  instanceId: string;
  browserVersion: string;
}

export interface PlatformAdapter {
  readonly keepalivePeriodMinutes: number;
  readonly inferFocusFromTabs?: boolean;
  loadMode(): Promise<RuntimeMode | null>;
  loadBrowserVersion(): Promise<string>;
  getFocusedWindow(): Promise<number>;
  createTransport(hooks: TransportHooks, getHelloMeta: () => HelloMeta, heartbeat: () => ExtToApp): Transport;
  addFocusListener(listener: (windowId: number) => void): void;
  onReload?(targetVersion: string): Promise<void> | void;
}

function snapshot(t: chrome.tabs.Tab): TabSnapshot | null {
  if (t.id === undefined || t.id < 0) return null;
  return {
    id: t.id,
    windowId: t.windowId ?? 0,
    url: t.url,
    title: t.title,
    audible: t.audible,
    muted: t.mutedInfo?.muted,
    active: t.active,
  };
}

async function loadInstanceId(): Promise<string> {
  const { instanceId: id } = (await ext.storage.local.get("instanceId")) as { instanceId?: string };
  if (id) return id;
  const fresh = crypto.randomUUID();
  await ext.storage.local.set({ instanceId: fresh });
  return fresh;
}

export function startRuntime(adapter: PlatformAdapter): void {
  const VERSION = ext.runtime.getManifest().version;
  const OWN_PAGES = ext.runtime.getURL("");

  let instanceId = "";
  let browserVersion = "";
  let managed = false;
  let failClosed = false;
  let needsInject = false;
  let offlineTimer: ReturnType<typeof setTimeout> | undefined;

  const sendContent = (tabId: number, msg: ToContent, frameId?: number) => sendToTab(tabId, msg, frameId);

  function blockedUrl(payload: BlockPayload): string {
    return ext.runtime.getURL(`blocked.html#${encodeJson(payload)}`);
  }

  const transport = adapter.createTransport(
    {
      onReady: (ack) => {
        if (ack.paired && !failClosed) {
          failClosed = true;
          void ext.storage.local.set({ everPaired: true });
        }
        if (needsInject) {
          needsInject = false;
          void injectIntoOpenTabs();
        }
        markConnected();
        core.onConnected(ack.paired);
        if (adapter.onReload && isNewerVersion(ack.extension_version, VERSION)) {
          void adapter.onReload(ack.extension_version);
        }
      },
      onClosed: () => {
        core.onDisconnected();
        if (failClosed) void markDisconnected();
      },
      onMessage: (msg) => onAppMessage(msg),
    },
    () => ({ extensionVersion: VERSION, instanceId, browserVersion }),
    (): ExtToApp => ({ type: "heartbeat", window_focused: core.windowFocused() }),
  );

  const core = new Core(
    {
      now: () => Date.now(),
      setTimeout: (fn, ms) => setTimeout(fn, ms),
      send: (m) => transport.send(m),
      nextId: () => transport.nextId(),
      showGuard: async (tabId, guard: Guard) => (await sendContent(tabId, { type: "guard", guard })) === true,
      restorePage: (tabId, url) => void ext.tabs.update(tabId, { url }).catch(() => undefined),
      openBlockPage: (tabId, p) => {
        void ext.tabs.update(tabId, { url: blockedUrl({ ...p, replaced: false }) }).catch(() => undefined);
      },
      requestRefresh: (tabId) => void sendContent(tabId, { type: "refresh" }, 0),
      saveAccepted: (entries) =>
        void sessionArea()
          .set({ accepted: entries })
          .catch(() => undefined),
    },
    OWN_PAGES,
  );

  function onAppMessage(msg: AppToExt): void {
    switch (msg.type) {
      case "hello_ack":
        if (msg.paired && !failClosed) {
          failClosed = true;
          void ext.storage.local.set({ everPaired: true });
        }
        core.onConnected(msg.paired);
        break;
      case "decision":
        core.onDecision(msg);
        break;
      case "recheck":
        core.onRecheck(msg);
        break;
      case "reload":
        void adapter.onReload?.(msg.extension_version);
        break;
      case "request_resolved":
        if (msg.status === "approved") core.onRequestApproved(msg.request_id);
        void sessionArea()
          .set({ [requestKey(msg.request_id)]: msg.status })
          .catch(() => undefined);
        break;
      default:
        break;
    }
  }

  // ---- Fail-closed timer (survives background restarts) ----

  async function markDisconnected(): Promise<void> {
    const { disconnectedSince } = (await sessionArea()
      .get("disconnectedSince")
      .catch(() => ({}))) as {
      disconnectedSince?: number;
    };
    if (transport.isReady()) return;
    const since = disconnectedSince ?? Date.now();
    if (disconnectedSince === undefined)
      await sessionArea()
        .set({ disconnectedSince: since })
        .catch(() => undefined);
    clearTimeout(offlineTimer);
    const wait = since + OFFLINE_AFTER_MS - Date.now();
    if (wait <= 0) core.setOffline(true);
    else offlineTimer = setTimeout(() => !transport.isReady() && core.setOffline(true), wait);
  }

  function markConnected(): void {
    clearTimeout(offlineTimer);
    void sessionArea()
      .remove("disconnectedSince")
      .catch(() => undefined);
    core.setOffline(false);
  }

  // ---- Init ----

  const initialized = (async () => {
    const mode = await adapter.loadMode();
    if (!mode) {
      await ext.alarms?.clear("keepalive").catch(() => undefined);
      return;
    }
    managed = true;
    failClosed = mode.failClosed;
    ext.alarms?.create("keepalive", { periodInMinutes: adapter.keepalivePeriodMinutes });
    const [tabs, initialFocused, stored] = await Promise.all([
      ext.tabs.query({}),
      adapter.getFocusedWindow().catch(() => WINDOW_NONE),
      sessionArea()
        .get("accepted")
        .catch(() => ({})) as Promise<{ accepted?: [string, number][] }>,
    ]);
    [instanceId, browserVersion] = await Promise.all([loadInstanceId(), adapter.loadBrowserVersion()]);
    const snaps = tabs.map(snapshot).filter((s): s is TabSnapshot => !!s);
    let focused = initialFocused;
    if (focused === WINDOW_NONE && adapter.inferFocusFromTabs) {
      const active = snaps.find((s) => s.active && isWebUrl(s.url)) ?? snaps.find((s) => s.active);
      if (active) focused = active.windowId;
    }
    core.init(snaps, focused, stored.accepted ?? []);
    if (failClosed) {
      await markDisconnected();
      for (const tab of snaps) {
        if (!isWebUrl(tab.url)) continue;
        void sendContent(tab.id, { type: "current_guard" }, 0).then((g) => {
          if (g && typeof g === "object" && "mode" in g) core.recoverGuard(tab.id, g as Guard);
        });
      }
    }
    void transport.start();
  })();

  // ---- Browser events (registered synchronously, as MV3 requires) ----

  adapter.addFocusListener((windowId) => void initialized.then(() => managed && core.onFocus(windowId)));
  ext.tabs.onActivated.addListener(({ tabId, windowId }) => {
    void initialized.then(() => {
      if (!managed) return;
      const wid = windowId ?? 0;
      if (adapter.inferFocusFromTabs && !core.windowFocused()) core.onFocus(wid);
      core.onActivated(tabId, wid);
    });
  });
  ext.tabs.onUpdated.addListener((_id, change, tab) => {
    void initialized.then(() => {
      if (!managed) return;
      const s = snapshot(tab);
      if (s) {
        if (adapter.inferFocusFromTabs && s.active && !core.windowFocused()) core.onFocus(s.windowId);
        core.onUpdated(s);
      }
      if (change.url && isWebUrl(change.url) && tab.id !== undefined) void sendContent(tab.id, { type: "refresh" }, 0);
    });
  });
  ext.tabs.onRemoved.addListener((tabId) => void initialized.then(() => managed && core.onRemoved(tabId)));
  ext.tabs.onReplaced?.addListener((added, removed) => {
    void initialized.then(async () => {
      if (!managed) return;
      core.onRemoved(removed);
      const tab = await ext.tabs.get(added).catch(() => null);
      const s = tab ? snapshot(tab) : null;
      if (s) core.onUpdated(s);
    });
  });

  ext.alarms?.onAlarm.addListener(
    () =>
      void initialized.then(() => {
        if (managed) void transport.start();
      }),
  );

  ext.runtime.onInstalled.addListener(
    () =>
      void initialized.then(() => {
        if (!managed) return;
        if (failClosed) void injectIntoOpenTabs();
        else needsInject = true;
      }),
  );

  /** Open tabs do not get content scripts after install or reload. */
  async function injectIntoOpenTabs(): Promise<void> {
    if (!ext.scripting?.executeScript) return;
    const tabs = await ext.tabs.query({ url: ["http://*/*", "https://*/*"] }).catch(() => []);
    for (const t of tabs) {
      if (t.id === undefined) continue;
      const target = { tabId: t.id, allFrames: true };
      if (/^https:\/\/(www\.|m\.)?youtube\.com\//.test(t.url ?? "")) {
        void ext.scripting
          .executeScript({ target: { tabId: t.id }, files: ["youtube-main.js"], world: "MAIN" })
          .catch(() => undefined);
      }
      void ext.scripting.executeScript({ target, files: ["content.js"] }).catch(() => undefined);
    }
  }

  ext.runtime.onMessage.addListener((msg: ToBackground, sender, sendResponse) => {
    void initialized.then(() => handle(msg, sender)).then(sendResponse, () => sendResponse(undefined));
    return true;
  });

  async function handle(msg: ToBackground, sender: chrome.runtime.MessageSender): Promise<unknown> {
    if (!managed) return msg.type === "guard?" ? { mode: "none" } : undefined;
    const tab = sender.tab;
    if (tab?.id === undefined) return undefined;
    // Block page messages come only from the extension's own pages, not from content scripts.
    const fromOwnPage = sender.url?.startsWith(OWN_PAGES + "blocked.html") ?? false;
    const embedded = fromOwnPage && (!!sender.frameId || isWebUrl(tab.url));
    if (msg.type === "access_request" || msg.type === "block_choice") {
      if (!fromOwnPage) return undefined;
      const p = core.restrictionFor(tab.id);
      if (
        !p ||
        msg.payload.subject_key !== p.subject_key ||
        msg.payload.check_id !== p.check_id ||
        msg.payload.mode !== p.mode
      )
        return undefined;
      if (msg.type === "access_request") return accessRequest(tab.id, p, msg.request_id, msg.message);
      if (p.mode === "challenge") core.onChallengeChoice(tab.id, msg.choice);
      if (embedded && msg.choice === "go_back") await sendContent(tab.id, { type: "go_back" }, 0);
      return true;
    }
    switch (msg.type) {
      case "page":
        if ((sender.frameId ?? 0) === 0) {
          const wid = tab.windowId ?? 0;
          if (adapter.inferFocusFromTabs && msg.visible && !core.windowFocused()) core.onFocus(wid);
          core.onPage(tab.id, wid, msg.info, msg.media_playing, msg.visible);
        }
        return true;
      case "media":
        if (adapter.inferFocusFromTabs && msg.visible && !core.windowFocused()) core.onFocus(tab.windowId ?? 0);
        core.onMedia(tab.id, msg.playing, msg.visible);
        return true;
      case "guard?":
        return core.guardFor(tab.id);
      case "guard_ready":
        if (embedded) core.onGuardReady(tab.id, msg.subject_key);
        return true;
      case "close_tab":
        await ext.tabs.remove(tab.id).catch(() => undefined);
        return true;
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
      id: transport.nextId(),
      tab_id: tabId,
      request_id: UUID.test(requestId) ? requestId : crypto.randomUUID(),
      subject: p.subject,
    };
    if (p.check_id) req.check_id = p.check_id;
    if (message) req.message = message.slice(0, 300);
    try {
      const ack = await transport.request(req);
      if (ack.type !== "access_request_ack") return { ok: false };
      core.trackRequest(tabId, p.subject_key, ack.request_id);
      if (ack.status === "approved") core.onRequestApproved(ack.request_id);
      await sessionArea()
        .set({ [requestKey(ack.request_id)]: ack.status })
        .catch(() => undefined);
      return { ok: true, request_id: ack.request_id, status: ack.status, expires_at: ack.expires_at };
    } catch {
      return { ok: false };
    }
  }
}
