// Browser extension namespace helper for Chrome MV3 and Safari MV3 (iPadOS 17+).

type NativeMessagingRuntime = typeof chrome.runtime & {
  sendNativeMessage?: (application: string, message: unknown) => Promise<unknown>;
};

export type BrowserNamespace = Omit<typeof chrome, "runtime"> & {
  runtime: NativeMessagingRuntime;
};

const globalScope = globalThis as typeof globalThis & {
  browser?: BrowserNamespace;
  chrome?: BrowserNamespace;
};

export const ext: BrowserNamespace = (globalScope.browser ?? globalScope.chrome) as BrowserNamespace;

export function sessionArea(): chrome.storage.StorageArea {
  return ext.storage.session ?? ext.storage.local;
}

export function sessionAreaName(): "session" | "local" {
  return ext.storage.session ? "session" : "local";
}

export function sendToTab(tabId: number, msg: unknown, frameId?: number): Promise<unknown> {
  const result =
    frameId === undefined ? ext.tabs.sendMessage(tabId, msg) : ext.tabs.sendMessage(tabId, msg, { frameId });
  return Promise.resolve(result).catch(() => undefined);
}

export function sendNativeMessage(application: string, message: unknown): Promise<unknown> {
  const fn = ext.runtime.sendNativeMessage;
  if (!fn) return Promise.reject(new Error("native messaging unavailable"));
  return Promise.resolve(fn.call(ext.runtime, application, message));
}

export function parseSafariVersion(userAgent: string): string {
  return /Version\/([\d.]+)/.exec(userAgent)?.[1] ?? "safari";
}
