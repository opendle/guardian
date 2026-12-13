import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Core, READY_WAIT_MS, WINDOW_NONE, type Env, type TabSnapshot } from "../../src/background/core";
import type { PageInfo } from "../../src/content/extract";
import { encodeJson } from "../../src/shared/b64";
import type { BlockPayload, Guard } from "../../src/shared/messages";
import { parseAppMessage, type Decision, type ExtToApp } from "../../src/shared/protocol";

const CONTRACTS = join(import.meta.dirname, "../../../contracts/extension/v1");
const contract = (name: string) =>
  JSON.parse(readFileSync(join(CONTRACTS, name), "utf8")) as { direction: string; message: Record<string, unknown> };

const OWN = "chrome-extension://bmelmhjknkcpdfhhpjhdmdpbjmjogcag/";

class FakeEnv implements Env {
  sent: ExtToApp[] = [];
  guards: { tabId: number; guard: Guard }[] = [];
  restored: { tabId: number; url: string }[] = [];
  blocks: { tabId: number; payload: Omit<BlockPayload, "replaced"> }[] = [];
  refreshes: number[] = [];
  scriptable = true;
  connected = true;
  private n = 0;
  now = () => Date.now();
  setTimeout = (fn: () => void, ms: number) => setTimeout(fn, ms);
  send = (m: ExtToApp) => {
    if (!this.connected) return false;
    this.sent.push(m);
    return true;
  };
  nextId = () => String(++this.n);
  showGuard = (tabId: number, guard: Guard) => {
    this.guards.push({ tabId, guard });
    return Promise.resolve(this.scriptable);
  };
  restorePage = (tabId: number, url: string) => {
    this.restored.push({ tabId, url });
  };
  openBlockPage = (tabId: number, payload: Omit<BlockPayload, "replaced">) => {
    this.blocks.push({ tabId, payload });
  };
  requestRefresh = (tabId: number) => {
    this.refreshes.push(tabId);
  };
  saveAccepted = () => undefined;

  ofType<T extends ExtToApp["type"]>(type: T): Extract<ExtToApp, { type: T }>[] {
    return this.sent.filter((m): m is Extract<ExtToApp, { type: T }> => m.type === type);
  }
  lastGuard(tabId: number): Guard | undefined {
    return this.guards.filter((g) => g.tabId === tabId).at(-1)?.guard;
  }
}

function page(url: string, title = "Page", extra: Partial<PageInfo> = {}): PageInfo {
  return { url, title, meta: { site: null }, complete: true, ...extra };
}

function decision(tabId: number, url: string, verdict: Decision["decision"], extra: Partial<Decision> = {}): Decision {
  return { type: "decision", tab_id: tabId, subject_key: `web:${url}`, decision: verdict, ...extra };
}

let env: FakeEnv;
let core: Core;

beforeEach(() => {
  vi.useFakeTimers();
  env = new FakeEnv();
  core = new Core(env, OWN);
});
afterEach(() => vi.useRealTimers());

function start(
  tabs: TabSnapshot[] = [{ id: 1, windowId: 10, url: "https://a.test/", title: "A", active: true }],
  focused = 10,
) {
  core.init(tabs, focused);
  core.onConnected(true);
}

describe("checks", () => {
  it("checks the active tab of the focused window once page info is ready", () => {
    start();
    expect(env.ofType("check")).toHaveLength(0);
    expect(env.refreshes).toEqual([1]);
    core.onPage(1, 10, page("https://a.test/#x", "A page"), false);
    const checks = env.ofType("check");
    expect(checks).toHaveLength(1);
    expect(checks[0]).toMatchObject({ tab_id: 1, subject: { kind: "web", url: "https://a.test/", title: "A page" } });
  });

  it("checks without page info after the ready timeout", () => {
    start();
    vi.advanceTimersByTime(READY_WAIT_MS);
    expect(env.ofType("check")).toHaveLength(1);
    expect(env.ofType("check")[0]?.subject).toEqual({
      kind: "web",
      url: "https://a.test/",
      title: "A",
      meta: { site: null },
    });
  });

  it("checks non-web pages at once", () => {
    start([{ id: 1, windowId: 10, url: "chrome://newtab/", title: "New Tab", active: true }]);
    expect(env.ofType("check")[0]?.subject.url).toBe("chrome://newtab/");
  });

  it("waits for the YouTube channel up to the ready timeout", () => {
    start([{ id: 1, windowId: 10, url: "https://www.youtube.com/watch?v=abc", title: "YouTube", active: true }]);
    core.onPage(1, 10, page("https://www.youtube.com/watch?v=abc", "x", { complete: false }), false);
    expect(env.ofType("check")).toHaveLength(0);
    vi.advanceTimersByTime(1000);
    core.onPage(
      1,
      10,
      page("https://www.youtube.com/watch?v=abc", "x", {
        meta: { site: "youtube", page: "watch", video_id: "abc", channel_id: "UC1" },
      }),
      false,
    );
    expect(env.ofType("check")).toHaveLength(1);
    expect(env.ofType("check")[0]?.subject.meta.channel_id).toBe("UC1");
  });

  it("does not check the same subject twice, but checks again on tab switch and window focus", () => {
    start([
      { id: 1, windowId: 10, url: "chrome://newtab/", title: "", active: true },
      { id: 2, windowId: 10, url: "chrome://settings/", title: "", active: false },
    ]);
    core.onUpdated({ id: 1, windowId: 10, title: "New" });
    expect(env.ofType("check")).toHaveLength(1);
    core.onActivated(2, 10);
    core.onActivated(1, 10);
    expect(env.ofType("check")).toHaveLength(3);
    core.onFocus(WINDOW_NONE);
    core.onFocus(10);
    expect(env.ofType("check")).toHaveLength(4);
  });

  it("checks on SPA navigation (new subject key)", () => {
    start([{ id: 1, windowId: 10, url: "chrome://a/", title: "", active: true }]);
    core.onUpdated({ id: 1, windowId: 10, url: "chrome://b/" });
    expect(env.ofType("check").map((c) => c.subject.url)).toEqual(["chrome://a/", "chrome://b/"]);
  });

  it("does not check when no window is focused or when not paired", () => {
    core.init([{ id: 1, windowId: 10, url: "chrome://a/", active: true }], WINDOW_NONE);
    core.onConnected(true);
    expect(env.ofType("check")).toHaveLength(0);
    core.onConnected(false);
    core.onFocus(10);
    expect(env.ofType("check")).toHaveLength(0);
  });

  it("ignores extension pages", () => {
    start([{ id: 1, windowId: 10, url: `${OWN}blocked.html#x`, title: "", active: true }]);
    expect(env.ofType("check")).toHaveLength(0);
    vi.advanceTimersByTime(100);
    expect(env.ofType("state").at(-1)).toEqual({ type: "state", window_focused: true, tab: null });
  });

  it("re-checks on recheck for the active subject", () => {
    start([{ id: 1, windowId: 10, url: "chrome://a/", active: true }]);
    core.onRecheck({ type: "recheck", subject_keys: ["web:chrome://other/"] });
    core.onRecheck({ type: "recheck", subject_keys: ["web:chrome://a/"] });
    core.onRecheck({ type: "recheck", all: true });
    expect(env.ofType("check")).toHaveLength(3);
  });
});

describe("decisions", () => {
  const url = "https://a.test/";
  const ready = () => {
    start();
    core.onPage(1, 10, page(url, "A"), false);
  };

  it("keeps a slow check and an AI approval silent", () => {
    ready();
    core.onDecision(decision(1, url, "pending"));
    vi.advanceTimersByTime(5000);
    expect(env.lastGuard(1)).toBeUndefined();
    core.onDecision(decision(1, url, "allow", { source: "llm", reason: "Great video." }));
    expect(env.guards).toEqual([{ tabId: 1, guard: { mode: "none" } }]);
    expect(env.blocks).toHaveLength(0);
  });

  it("keeps the existing restriction until the latest check completes", () => {
    ready();
    const first = env.ofType("check")[0]!.id;
    core.onDecision(decision(1, url, "block", { reply_to: first }));
    core.onRecheck({ type: "recheck", all: true });
    const second = env.ofType("check")[1]!.id;
    core.onDecision(decision(1, url, "pending", { reply_to: second }));
    core.onDecision(decision(1, url, "allow", { reply_to: first }));
    expect(core.guardFor(1)).toMatchObject({
      mode: "restricted",
      payload: { mode: "block", reason: expect.stringMatching(/\S/) },
    });
    core.onDecision(decision(1, url, "allow", { reply_to: second }));
    core.onDecision(decision(1, url, "block", { reply_to: first }));
    expect(core.guardFor(1)).toEqual({ mode: "none" });
  });

  it("uses the fallback page only if the restriction frame fails to load", async () => {
    ready();
    core.onDecision(decision(1, url, "block"));
    await vi.advanceTimersByTimeAsync(3000);
    expect(env.blocks[0]).toMatchObject({ tabId: 1, payload: { mode: "block", url } });
  });

  it("never redirects a tab after the parent unlocks it", async () => {
    ready();
    core.onDecision(decision(1, url, "block"));
    await vi.advanceTimersByTimeAsync(500);
    core.onDecision(decision(1, url, "allow"));
    await vi.advanceTimersByTimeAsync(3000);
    expect(env.blocks).toHaveLength(0);
  });

  it("ignores decisions for another subject", () => {
    ready();
    core.onDecision(decision(1, "https://other.test/", "block"));
    expect(env.blocks).toHaveLength(0);
  });

  it("keeps the blocked page in place and shows the reason", async () => {
    ready();
    core.onDecision(decision(1, url, "block", { reason: "Not now.", check_id: "c1" }));
    core.onGuardReady(1, `web:${url}`);
    await vi.advanceTimersByTimeAsync(3000);
    expect(env.blocks).toHaveLength(0);
    expect(env.lastGuard(1)).toEqual({
      mode: "restricted",
      payload: {
        mode: "block",
        replaced: true,
        url,
        subject_key: `web:${url}`,
        reason: "Not now.",
        check_id: "c1",
        subject: { kind: "web", url, title: "A", meta: { site: null } },
      },
    });
  });

  it("shows the challenge, sends the choice, and does not repeat it after continue", async () => {
    ready();
    core.onDecision(decision(1, url, "challenge", { reason: "Long day.", check_id: "c2" }));
    expect(env.lastGuard(1)).toMatchObject({ mode: "restricted", payload: { mode: "challenge", reason: "Long day." } });
    core.onChallengeChoice(1, "continue");
    expect(env.ofType("challenge_response")[0]).toMatchObject({ tab_id: 1, check_id: "c2", choice: "continue" });
    expect(env.lastGuard(1)).toEqual({ mode: "none" });
    vi.advanceTimersByTime(60 * 60 * 1000);
    core.onDecision(decision(1, url, "challenge", { check_id: "c2" }));
    expect(env.lastGuard(1)).toEqual({ mode: "none" });
    core.onDecision(decision(1, url, "challenge", { check_id: "c3" }));
    expect(env.lastGuard(1)).toMatchObject({ mode: "restricted", payload: { mode: "challenge", check_id: "c3" } });
  });

  it("rechecks a background restriction after the worker wakes", async () => {
    ready();
    core.onDecision(decision(1, url, "block"));
    const guard = core.guardFor(1);
    const restarted = new Core(env, OWN);
    restarted.init([{ id: 1, windowId: 10, url }], WINDOW_NONE);
    restarted.recoverGuard(1, guard);
    restarted.onConnected(true);
    await vi.advanceTimersByTimeAsync(READY_WAIT_MS);
    expect(env.ofType("check")).toHaveLength(2);
    restarted.onDecision(decision(1, url, "allow"));
    expect(restarted.guardFor(1)).toEqual({ mode: "none" });
  });

  it("limits an offline continuation without a check ID to one minute", () => {
    ready();
    const d = decision(1, url, "challenge", { source: "default" });
    core.onDecision(d);
    core.onChallengeChoice(1, "continue");
    core.onDecision(d);
    expect(env.lastGuard(1)).toEqual({ mode: "none" });
    vi.advanceTimersByTime(60_000);
    core.onDecision(d);
    expect(env.lastGuard(1)).toMatchObject({
      mode: "restricted",
      payload: { mode: "challenge", reason: "Guardian could not check this page." },
    });
  });

  it("uses the block page for a challenge where no content script runs", async () => {
    env.scriptable = false;
    ready();
    core.onDecision(decision(1, url, "challenge", { check_id: "c4" }));
    await Promise.resolve();
    await Promise.resolve();
    expect(env.blocks[0]?.payload.mode).toBe("challenge");
  });

  it("reports the original subject for a fallback page and restores it on unlock", () => {
    const original = "chrome://version/";
    const subject = { kind: "web", url: original, title: "Version", meta: { site: null } };
    const fallback = { mode: "block", subject, subject_key: `web:${original}`, url: original, replaced: false };
    start([{ id: 1, windowId: 10, url: OWN + "blocked.html#" + encodeJson(fallback), active: true }]);
    expect(core.currentState().tab).toMatchObject({ subject, media_playing: false });
    expect(env.ofType("check")[0]?.subject).toEqual(subject);
    core.onDecision(decision(1, original, "allow"));
    expect(env.restored).toEqual([{ tabId: 1, url: original }]);
  });

  it("ignores the old challenge when the tab changes subject", () => {
    ready();
    core.onDecision(decision(1, url, "challenge"));
    core.onUpdated({ id: 1, windowId: 10, url: "https://b.test/" });
    core.onChallengeChoice(1, "continue");
    expect(env.ofType("challenge_response")).toHaveLength(0);
    expect(core.guardFor(1)).toEqual({ mode: "none" });
  });
});

describe("fail-closed", () => {
  it("shows the offline guard on every web tab and restores state when back", () => {
    start([
      { id: 1, windowId: 10, url: "https://a.test/", title: "A", active: true },
      { id: 2, windowId: 10, url: "chrome://settings/", title: "S", active: false },
    ]);
    core.onDisconnected();
    core.setOffline(true);
    expect(env.lastGuard(1)).toEqual({ mode: "offline" });
    expect(env.lastGuard(2)).toBeUndefined();
    expect(core.guardFor(1)).toEqual({ mode: "offline" });
    core.onConnected(true);
    core.setOffline(false);
    expect(env.lastGuard(1)).toEqual({ mode: "none" });
  });
});

describe("state (on-screen time)", () => {
  it("reports the active tab of the focused window, media, and null when unfocused", () => {
    start([
      { id: 1, windowId: 10, url: "https://a.test/", title: "A", active: true },
      { id: 2, windowId: 11, url: "https://b.test/", title: "B", active: true },
    ]);
    vi.advanceTimersByTime(100);
    expect(env.ofType("state").at(-1)?.tab).toMatchObject({ tab_id: 1, window_id: 10, media_playing: false });
    core.onMedia(1, true);
    vi.advanceTimersByTime(100);
    expect(env.ofType("state").at(-1)?.tab?.media_playing).toBe(true);
    core.onFocus(11);
    vi.advanceTimersByTime(100);
    expect(env.ofType("state").at(-1)?.tab).toMatchObject({ tab_id: 2, window_id: 11 });
    core.onMedia(1, false);
    core.onFocus(WINDOW_NONE);
    vi.advanceTimersByTime(100);
    expect(env.ofType("state").at(-1)).toEqual({ type: "state", window_focused: false, tab: null });
  });

  it("counts an audible tab as media playing", () => {
    start();
    core.onUpdated({ id: 1, windowId: 10, audible: true });
    vi.advanceTimersByTime(100);
    expect(env.ofType("state").at(-1)?.tab?.media_playing).toBe(true);
  });

  it("does not send the same state twice", () => {
    start();
    vi.advanceTimersByTime(100);
    const n = env.ofType("state").length;
    core.onUpdated({ id: 1, windowId: 10, title: "A" });
    vi.advanceTimersByTime(100);
    expect(env.ofType("state")).toHaveLength(n);
  });
});

describe("media tabs (background media)", () => {
  const twoWindows: TabSnapshot[] = [
    { id: 1, windowId: 10, url: "https://docs.test/", title: "Docs", active: true },
    { id: 2, windowId: 11, url: "https://video.test/v1", title: "Video", active: true },
    { id: 3, windowId: 11, url: "https://other.test/", title: "Other" },
  ];
  const mediaTabs = () => env.ofType("state").at(-1)?.media_tabs;
  const checksFor = (tabId: number) => env.ofType("check").filter((c) => c.tab_id === tabId);

  it("lists tabs the kid can hear or see, never the active tab of the focused window", () => {
    start(twoWindows);
    vi.advanceTimersByTime(100);
    expect(mediaTabs()).toBeUndefined();
    // Visible video in an unfocused window.
    core.onPage(2, 11, page("https://video.test/v1", "Video"), true, true);
    vi.advanceTimersByTime(100);
    expect(mediaTabs()).toEqual([
      {
        tab_id: 2,
        window_id: 11,
        subject: { kind: "web", url: "https://video.test/v1", title: "Video", meta: { site: null } },
      },
    ]);
    // Muted video in a hidden page does not count.
    core.onMedia(2, true, false);
    vi.advanceTimersByTime(100);
    expect(mediaTabs()).toBeUndefined();
    // Sound in a background tab counts, unless the tab is muted.
    core.onUpdated({ id: 3, windowId: 11, audible: true });
    vi.advanceTimersByTime(100);
    expect(mediaTabs()?.map((m) => m.tab_id)).toEqual([3]);
    core.onUpdated({ id: 3, windowId: 11, muted: true });
    vi.advanceTimersByTime(100);
    expect(mediaTabs()).toBeUndefined();
    // The focused tab is reported in `tab`, not twice.
    core.onUpdated({ id: 1, windowId: 10, audible: true });
    vi.advanceTimersByTime(100);
    expect(mediaTabs()).toBeUndefined();
    expect(env.ofType("state").at(-1)?.tab?.media_playing).toBe(true);
    // Chrome loses focus: the tab that plays becomes a media tab.
    core.onFocus(WINDOW_NONE);
    vi.advanceTimersByTime(100);
    expect(mediaTabs()?.map((m) => m.tab_id)).toEqual([1]);
  });

  it("checks a tab when it starts to play and enforces the decision on it", () => {
    start(twoWindows);
    vi.advanceTimersByTime(100);
    expect(checksFor(2)).toHaveLength(0);
    core.onPage(2, 11, page("https://video.test/v1", "Video"), true, true);
    expect(checksFor(2)).toHaveLength(1);
    // Same subject: no new check when media pauses and plays again.
    core.onMedia(2, false, true);
    core.onMedia(2, true, true);
    expect(checksFor(2)).toHaveLength(1);
    core.onDecision(decision(2, "https://video.test/v1", "challenge", { check_id: "c1" }));
    expect(env.lastGuard(2)).toMatchObject({ mode: "restricted", payload: { mode: "challenge" } });
    vi.advanceTimersByTime(100);
    expect(mediaTabs()).toBeUndefined();
  });

  it("blocks a background tab and checks it again after approval", () => {
    start(twoWindows);
    core.onPage(3, 11, page("https://other.test/", "Other"), false, false);
    core.onUpdated({ id: 3, windowId: 11, audible: true });
    expect(checksFor(3)).toHaveLength(1);
    vi.advanceTimersByTime(400);
    expect(env.lastGuard(3)).toBeUndefined();
    core.onDecision(decision(3, "https://other.test/", "block", { reason: "No." }));
    expect(env.lastGuard(3)).toMatchObject({ mode: "restricted", payload: { mode: "block", reason: "No." } });
    core.onUpdated({ id: 3, windowId: 11, audible: false });
    core.trackRequest(3, "web:https://other.test/", "req");
    core.onRequestApproved("other");
    expect(checksFor(3)).toHaveLength(1);
    core.onRequestApproved("req");
    expect(checksFor(3)).toHaveLength(2);
  });

  it("checks again when the subject changes while media plays (autoplay)", () => {
    start(twoWindows);
    core.onPage(2, 11, page("https://video.test/v1", "Video"), false, true);
    core.onUpdated({ id: 2, windowId: 11, audible: true });
    core.onDecision(decision(2, "https://video.test/v1", "allow"));
    core.onUpdated({ id: 2, windowId: 11, url: "https://video.test/v2" });
    core.onPage(2, 11, page("https://video.test/v2", "Video 2"), true, true);
    expect(checksFor(2).map((c) => c.subject.url)).toEqual(["https://video.test/v1", "https://video.test/v2"]);
  });

  it("uses the media state of a page report that came before the URL change", () => {
    start(twoWindows);
    core.onPage(2, 11, page("https://video.test/v1", "Video"), true, true);
    core.onPage(2, 11, page("https://video.test/v2", "Video 2"), true, true);
    core.onUpdated({ id: 2, windowId: 11, url: "https://video.test/v2" });
    expect(checksFor(2).map((c) => c.subject.url)).toEqual(["https://video.test/v1", "https://video.test/v2"]);
  });

  it("recheck covers media tabs, not idle background tabs", () => {
    start(twoWindows);
    core.onPage(1, 10, page("https://docs.test/", "Docs"), false);
    core.onPage(2, 11, page("https://video.test/v1", "Video"), false, true);
    core.onUpdated({ id: 2, windowId: 11, audible: true });
    expect(checksFor(1)).toHaveLength(1);
    expect(checksFor(2)).toHaveLength(1);
    core.onRecheck({ type: "recheck", subject_keys: ["web:https://video.test/v1", "web:https://other.test/"] });
    expect(checksFor(2)).toHaveLength(2);
    expect(checksFor(3)).toHaveLength(0);
    expect(checksFor(1)).toHaveLength(1);
    core.onRecheck({ type: "recheck", all: true });
    expect(checksFor(1)).toHaveLength(2);
    expect(checksFor(2)).toHaveLength(3);
  });

  it("checks a covered background tab again after its subject changes", () => {
    start(twoWindows);
    core.onUpdated({ id: 2, windowId: 11, audible: true });
    core.onDecision(decision(2, "https://video.test/v1", "challenge"));
    core.onUpdated({ id: 2, windowId: 11, audible: false, url: "https://video.test/v2" });
    expect(core.guardFor(2)).toEqual({ mode: "none" });
    vi.advanceTimersByTime(READY_WAIT_MS);
    expect(checksFor(2).at(-1)?.subject.url).toBe("https://video.test/v2");
  });

  it("forwards request_id and request_expires_at on block_ask decisions", () => {
    start();
    core.onPage(1, 10, page("https://a.test/", "A"), false);
    core.onDecision(
      decision(1, "https://a.test/", "block", {
        source: "llm",
        reason: "Asked a parent to check.",
        check_id: "c-ask-1",
        request_id: "req-1",
        request_expires_at: "2026-12-05T22:30:00.000Z",
      }),
    );
    expect(env.lastGuard(1)).toMatchObject({
      mode: "restricted",
      payload: {
        mode: "block",
        request_id: "req-1",
        request_expires_at: "2026-12-05T22:30:00.000Z",
      },
    });
  });
});

describe("contracts", () => {
  const files = readdirSync(CONTRACTS).filter((f) => f.endsWith(".json"));

  it("parses every app_to_ext example", () => {
    for (const f of files) {
      const c = contract(f);
      if (c.direction !== "app_to_ext") continue;
      expect(parseAppMessage(JSON.stringify(c.message)), f).not.toBeNull();
    }
  });

  it("builds state and check messages with the contract shape", () => {
    const ex = contract("state.json").message as {
      tab: { tab_id: number; window_id: number; subject: PageInfo & { meta: PageInfo["meta"] } };
    };
    const s = ex.tab.subject;
    start(
      [{ id: ex.tab.tab_id, windowId: ex.tab.window_id, url: s.url, title: s.title, active: true }],
      ex.tab.window_id,
    );
    core.onPage(ex.tab.tab_id, ex.tab.window_id, { url: s.url, title: s.title, meta: s.meta, complete: true }, true);
    vi.advanceTimersByTime(100);
    expect(env.ofType("state").at(-1)).toEqual(contract("state.json").message);
    const check = env.ofType("check")[0];
    const exCheck = contract("check.json").message;
    expect(Object.keys(check ?? {}).sort()).toEqual(Object.keys(exCheck).sort());
    expect(check?.subject).toEqual(exCheck.subject);
  });

  it("builds challenge_response with the contract shape", () => {
    const ex = contract("challenge_response.json").message as {
      tab_id: number;
      check_id: string;
      subject: { url: string; title: string; meta: PageInfo["meta"] };
    };
    start([{ id: ex.tab_id, windowId: 1, url: ex.subject.url, title: ex.subject.title, active: true }], 1);
    core.onPage(
      ex.tab_id,
      1,
      { url: ex.subject.url, title: ex.subject.title, meta: ex.subject.meta, complete: true },
      false,
    );
    core.onDecision(decision(ex.tab_id, ex.subject.url, "challenge", { check_id: ex.check_id }));
    core.onChallengeChoice(ex.tab_id, "go_back");
    const msg = env.ofType("challenge_response")[0];
    expect({ ...msg, id: "3" }).toEqual(ex);
  });

  it("builds state with media_tabs in the contract shape", () => {
    type Ex = { tab: { tab_id: number; window_id: number; subject: WebSubjectLike } };
    type WebSubjectLike = { url: string; title: string; meta: PageInfo["meta"] };
    const ex = contract("state-media-tabs.json").message as Ex & { media_tabs: Ex["tab"][] };
    const [bg] = ex.media_tabs as [Ex["tab"]];
    const info = (s: WebSubjectLike) => ({ url: s.url, title: s.title, meta: s.meta, complete: true });
    start(
      [
        { id: ex.tab.tab_id, windowId: ex.tab.window_id, url: ex.tab.subject.url, active: true },
        { id: bg.tab_id, windowId: bg.window_id, url: bg.subject.url, active: true },
      ],
      ex.tab.window_id,
    );
    core.onPage(ex.tab.tab_id, ex.tab.window_id, info(ex.tab.subject), false);
    core.onPage(bg.tab_id, bg.window_id, info(bg.subject), true, true);
    vi.advanceTimersByTime(100);
    expect(env.ofType("state").at(-1)).toEqual(ex);
  });

  it("keeps heartbeat and unfocused state in the contract shape", () => {
    core.init([], WINDOW_NONE);
    core.onConnected(true);
    expect(core.currentState()).toEqual(contract("state-unfocused.json").message);
    expect({ type: "heartbeat", window_focused: core.windowFocused() }).toEqual({
      ...contract("heartbeat.json").message,
      window_focused: false,
    });
  });
});
