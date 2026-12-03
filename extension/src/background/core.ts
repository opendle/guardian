// Tab tracking and enforcement state machine. No chrome.* calls here: index.ts wires the Env,
// so tests drive this class directly.
import { canonicalUrl, isWebUrl, subjectKey } from "../shared/canonical";
import { displayHost, displayTitle } from "../shared/display";
import type { PageInfo } from "../content/extract";
import type { BlockPayload, Guard } from "../shared/messages";
import type { Decision, ExtToApp, Recheck, State, WebSubject } from "../shared/protocol";

export const WINDOW_NONE = -1;
/** Max wait for page metadata (YouTube channel) before the check. Contract: 2 s. */
export const READY_WAIT_MS = 2000;
/** A continued challenge stays accepted for the max decision TTL. */
export const ACCEPT_MS = 15 * 60 * 1000;
const STATE_DEBOUNCE_MS = 50;

export interface Env {
  now(): number;
  setTimeout(fn: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
  /** Sends to the Mac app. Returns false when the socket is not open. */
  send(msg: ExtToApp): boolean;
  nextId(): string;
  /** Resolves false when no content script answered (chrome:// pages, Web Store). */
  showGuard(tabId: number, guard: Guard): Promise<boolean>;
  openBlockPage(tabId: number, payload: Omit<BlockPayload, "replaced">): void;
  requestRefresh(tabId: number): void;
  saveAccepted(entries: [string, number][]): void;
}

export interface TabSnapshot {
  id: number;
  windowId: number;
  url?: string;
  title?: string;
  audible?: boolean;
  active?: boolean;
}

interface Tab {
  id: number;
  windowId: number;
  url: string;
  title: string;
  audible: boolean;
  info?: PageInfo;
  mediaPlaying: boolean;
  guard: Guard;
  guardKey?: string;
  decision?: Decision;
  checkMsgId?: string;
  readyWaitKey?: string;
  readyForcedKey?: string;
  pendingTimer?: unknown;
}

export class Core {
  private tabs = new Map<number, Tab>();
  private activeByWindow = new Map<number, number>();
  private focusedWindow = WINDOW_NONE;
  private connected = false;
  private paired = false;
  private offline = false;
  private pendingDelayMs = 400;
  private lastChecked: { tabId: number; key: string } | null = null;
  private lastStateJson: string | null = null;
  private stateTimer: unknown;
  private accepted = new Map<string, number>();

  constructor(
    private env: Env,
    private ownUrlPrefix: string,
  ) {}

  init(tabs: TabSnapshot[], focusedWindow: number, accepted: [string, number][] = []): void {
    for (const s of tabs) {
      this.upsert(s);
      if (s.active) this.activeByWindow.set(s.windowId, s.id);
    }
    this.focusedWindow = focusedWindow;
    const now = this.env.now();
    for (const [k, exp] of accepted) if (exp > now) this.accepted.set(k, exp);
    this.scheduleState();
    this.evaluate();
  }

  // ---- Chrome events ----

  onFocus(windowId: number): void {
    if (windowId === this.focusedWindow) return;
    this.focusedWindow = windowId;
    this.lastChecked = null;
    this.scheduleState();
    this.evaluate();
  }

  onActivated(tabId: number, windowId: number): void {
    this.activeByWindow.set(windowId, tabId);
    const t = this.tabs.get(tabId);
    if (t) t.windowId = windowId;
    this.scheduleState();
    this.evaluate();
  }

  onUpdated(s: TabSnapshot): void {
    const t = this.tabs.get(s.id);
    const oldKey = t ? this.keyOf(t) : undefined;
    const tab = this.upsert(s);
    if (s.active) this.activeByWindow.set(s.windowId, s.id);
    if (oldKey !== this.keyOf(tab)) this.onKeyChange(tab);
    this.scheduleState();
    this.evaluate();
  }

  onRemoved(tabId: number): void {
    const t = this.tabs.get(tabId);
    if (t) this.env.clearTimeout(t.pendingTimer);
    this.tabs.delete(tabId);
    for (const [w, id] of this.activeByWindow) if (id === tabId) this.activeByWindow.delete(w);
    this.scheduleState();
  }

  onPage(tabId: number, windowId: number, info: PageInfo, mediaPlaying: boolean): void {
    const t = this.tabs.get(tabId) ?? this.upsert({ id: tabId, windowId, url: info.url, title: info.title });
    t.info = info;
    t.mediaPlaying = mediaPlaying;
    this.scheduleState();
    this.evaluate();
  }

  onMedia(tabId: number, playing: boolean): void {
    const t = this.tabs.get(tabId);
    if (!t || t.mediaPlaying === playing) return;
    t.mediaPlaying = playing;
    this.scheduleState();
  }

  // ---- Mac app connection ----

  onConnected(paired: boolean, pendingDelayMs?: number): void {
    this.connected = true;
    this.paired = paired;
    if (pendingDelayMs !== undefined) this.pendingDelayMs = pendingDelayMs;
    this.lastChecked = null;
    this.lastStateJson = null;
    if (!paired) for (const t of this.tabs.values()) this.applyGuard(t, { mode: "none" });
    this.flushState();
    this.evaluate();
  }

  onDisconnected(): void {
    this.connected = false;
    this.lastStateJson = null;
  }

  /** Fail-closed: the Mac app is unreachable. Every http(s) tab shows the offline overlay. */
  setOffline(offline: boolean): void {
    if (this.offline === offline) return;
    this.offline = offline;
    for (const t of this.tabs.values()) {
      if (isWebUrl(t.url)) void this.env.showGuard(t.id, offline ? { mode: "offline" } : t.guard);
    }
    if (!offline) {
      this.lastChecked = null;
      this.evaluate();
    }
  }

  isOffline(): boolean {
    return this.offline;
  }

  onDecision(d: Decision): void {
    const t = this.tabs.get(d.tab_id);
    if (!t) return;
    const key = this.keyOf(t);
    if (d.subject_key !== key) return;
    this.env.clearTimeout(t.pendingTimer);
    t.decision = d;
    switch (d.decision) {
      case "allow":
        this.applyGuard(t, { mode: "none" });
        break;
      case "pending":
        this.applyGuard(t, { mode: "pending" });
        break;
      case "challenge":
        if (this.isAccepted(key, d.check_id)) this.applyGuard(t, { mode: "none" });
        else this.applyGuard(t, this.challengeGuard(t, d));
        break;
      case "block":
        this.applyGuard(t, { mode: "pending" });
        this.env.openBlockPage(t.id, this.blockPayload(t, "block", d));
        break;
    }
  }

  /** The Mac app answered a check with `error`: it cannot decide, so do not keep the page covered. */
  onCheckError(msgId: string): void {
    for (const t of this.tabs.values()) {
      if (t.checkMsgId !== msgId) continue;
      this.env.clearTimeout(t.pendingTimer);
      if (t.guard.mode === "pending") this.applyGuard(t, { mode: "none" });
    }
  }

  onRecheck(r: Recheck): void {
    const id = this.activeTabId();
    const t = id === undefined ? undefined : this.tabs.get(id);
    if (!t) return;
    if (r.all || r.subject_keys?.includes(this.keyOf(t))) {
      this.lastChecked = null;
      this.evaluate();
    }
  }

  // ---- Kid choices ----

  onChallengeChoice(tabId: number, choice: "continue" | "go_back"): void {
    const t = this.tabs.get(tabId);
    const d = t?.decision;
    if (!t || !d || d.decision !== "challenge" || d.subject_key !== this.keyOf(t)) return;
    this.sendChallengeResponse(tabId, this.subjectOf(t), d.check_id, choice);
    if (choice === "continue") {
      this.accept(d.subject_key, d.check_id);
      this.applyGuard(t, { mode: "none" });
    }
  }

  /** Challenge shown on blocked.html (pages without content scripts). */
  onBlockPageChoice(tabId: number, payload: BlockPayload, choice: "continue" | "go_back"): void {
    this.sendChallengeResponse(tabId, payload.subject, payload.check_id, choice);
    if (choice === "continue") this.accept(payload.subject_key, payload.check_id);
  }

  /** Guard to show in a content script that just started. */
  guardFor(tabId: number): Guard {
    const t = this.tabs.get(tabId);
    if (!t) return this.offline ? { mode: "offline" } : { mode: "none" };
    if (this.offline && isWebUrl(t.url)) return { mode: "offline" };
    return t.guardKey === this.keyOf(t) ? t.guard : { mode: "none" };
  }

  windowFocused(): boolean {
    return this.focusedWindow !== WINDOW_NONE;
  }

  currentState(): State {
    const id = this.activeTabId();
    const t = id === undefined ? undefined : this.tabs.get(id);
    const tab =
      t && !this.isOwnPage(t.url)
        ? {
            tab_id: t.id,
            window_id: t.windowId,
            subject: this.subjectOf(t),
            media_playing: t.mediaPlaying || t.audible,
          }
        : null;
    return { type: "state", window_focused: this.windowFocused(), tab };
  }

  // ---- Internals ----

  private upsert(s: TabSnapshot): Tab {
    let t = this.tabs.get(s.id);
    if (!t) {
      t = {
        id: s.id,
        windowId: s.windowId,
        url: s.url ?? "",
        title: s.title ?? "",
        audible: !!s.audible,
        mediaPlaying: false,
        guard: { mode: "none" },
      };
      this.tabs.set(s.id, t);
    }
    t.windowId = s.windowId;
    if (s.url !== undefined) t.url = s.url;
    if (s.title !== undefined) t.title = s.title;
    if (s.audible !== undefined) t.audible = s.audible;
    return t;
  }

  private onKeyChange(t: Tab): void {
    t.readyWaitKey = undefined;
    t.readyForcedKey = undefined;
    t.mediaPlaying = false;
    // Keep a challenged page covered until the new subject has a decision.
    if (t.guard.mode === "challenge" || t.guard.mode === "pending") this.applyGuard(t, { mode: "pending" });
  }

  private activeTabId(): number | undefined {
    return this.focusedWindow === WINDOW_NONE ? undefined : this.activeByWindow.get(this.focusedWindow);
  }

  private isOwnPage(url: string): boolean {
    return url.startsWith(this.ownUrlPrefix);
  }

  private keyOf(t: Tab): string {
    return subjectKey(canonicalUrl(t.url));
  }

  private matchingInfo(t: Tab): PageInfo | undefined {
    return t.info && canonicalUrl(t.info.url) === canonicalUrl(t.url) ? t.info : undefined;
  }

  private subjectOf(t: Tab): WebSubject {
    const url = canonicalUrl(t.url);
    const info = this.matchingInfo(t);
    if (!info) return { kind: "web", url, title: t.title, meta: { site: null } };
    const s: WebSubject = { kind: "web", url, title: info.title || t.title, meta: info.meta };
    if (info.description) s.description = info.description;
    return s;
  }

  private isReady(t: Tab): boolean {
    if (!isWebUrl(t.url)) return true;
    return !!this.matchingInfo(t)?.complete || t.readyForcedKey === this.keyOf(t);
  }

  private evaluate(): void {
    const id = this.activeTabId();
    const t = id === undefined ? undefined : this.tabs.get(id);
    // about:blank is the start state of new tabs and popups: nothing to decide.
    if (!t || !t.url || t.url === "about:blank" || this.isOwnPage(t.url)) return;
    const key = this.keyOf(t);
    if (this.lastChecked?.tabId === t.id && this.lastChecked.key === key) return;
    if (!this.connected || !this.paired) return;
    if (!this.isReady(t)) {
      if (t.readyWaitKey !== key) {
        t.readyWaitKey = key;
        if (!this.matchingInfo(t)) this.env.requestRefresh(t.id);
        this.env.setTimeout(() => {
          if (this.keyOf(t) !== key) return;
          t.readyForcedKey = key;
          this.evaluate();
        }, READY_WAIT_MS);
      }
      return;
    }
    this.flushState();
    const msgId = this.env.nextId();
    if (!this.env.send({ type: "check", id: msgId, tab_id: t.id, subject: this.subjectOf(t) })) return;
    this.lastChecked = { tabId: t.id, key };
    t.checkMsgId = msgId;
    this.env.clearTimeout(t.pendingTimer);
    t.pendingTimer = this.env.setTimeout(() => {
      if (this.keyOf(t) === key && t.decision?.subject_key !== key) this.applyGuard(t, { mode: "pending" });
    }, this.pendingDelayMs);
  }

  private applyGuard(t: Tab, guard: Guard): void {
    t.guard = guard;
    t.guardKey = this.keyOf(t);
    if (this.offline && isWebUrl(t.url)) return;
    void this.env.showGuard(t.id, guard).then((shown) => {
      if (!shown && guard.mode === "challenge" && t.decision) {
        this.env.openBlockPage(t.id, this.blockPayload(t, "challenge", t.decision));
      }
    });
  }

  private challengeGuard(t: Tab, d: Decision): Guard {
    const s = this.subjectOf(t);
    const g: Guard = { mode: "challenge", host: displayHost(s.url), title: displayTitle(s) };
    if (d.reason) g.reason = d.reason;
    return g;
  }

  private blockPayload(t: Tab, mode: "block" | "challenge", d: Decision): Omit<BlockPayload, "replaced"> {
    const p: Omit<BlockPayload, "replaced"> = {
      mode,
      url: t.url,
      subject_key: d.subject_key,
      subject: this.subjectOf(t),
    };
    if (d.reason) p.reason = d.reason;
    if (d.check_id) p.check_id = d.check_id;
    return p;
  }

  private sendChallengeResponse(
    tabId: number,
    subject: WebSubject,
    checkId: string | null | undefined,
    choice: "continue" | "go_back",
  ): void {
    const msg: ExtToApp = { type: "challenge_response", id: this.env.nextId(), tab_id: tabId, subject, choice };
    if (checkId) msg.check_id = checkId;
    this.env.send(msg);
  }

  private acceptKey(key: string, checkId: string | null | undefined): string {
    return `${key}|${checkId ?? ""}`;
  }

  private accept(key: string, checkId: string | null | undefined): void {
    const now = this.env.now();
    for (const [k, exp] of this.accepted) if (exp <= now) this.accepted.delete(k);
    this.accepted.set(this.acceptKey(key, checkId), now + ACCEPT_MS);
    this.env.saveAccepted([...this.accepted]);
  }

  private isAccepted(key: string, checkId: string | null | undefined): boolean {
    const exp = this.accepted.get(this.acceptKey(key, checkId));
    return exp !== undefined && exp > this.env.now();
  }

  private scheduleState(): void {
    if (this.stateTimer !== undefined) return;
    this.stateTimer = this.env.setTimeout(() => {
      this.stateTimer = undefined;
      this.flushState();
    }, STATE_DEBOUNCE_MS);
  }

  private flushState(): void {
    if (!this.connected) return;
    const state = this.currentState();
    const json = JSON.stringify(state);
    if (json === this.lastStateJson) return;
    if (this.env.send(state)) this.lastStateJson = json;
  }
}
