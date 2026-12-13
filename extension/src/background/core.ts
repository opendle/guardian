// Tab tracking and enforcement state machine. No chrome.* calls here: index.ts wires the Env,
// so tests drive this class directly.
import { canonicalUrl, isWebUrl, subjectKey } from "../shared/canonical";
import { decodeJson } from "../shared/b64";
import type { PageInfo } from "../content/extract";
import type { BlockPayload, Guard } from "../shared/messages";
import type { Decision, ExtToApp, MediaTab, Recheck, State, WebSubject } from "../shared/protocol";

export const WINDOW_NONE = -1;
/** Max wait for page metadata (YouTube channel) before the check. Contract: 2 s. */
export const READY_WAIT_MS = 2000;
// Only the same check ID can match. The device owns the decision lifetime.
const OFFLINE_ACCEPT_MS = 60_000;
const ACCEPT_MS = 24 * 60 * 60 * 1000;
const STATE_DEBOUNCE_MS = 50;

export interface Env {
  now(): number;
  setTimeout(fn: () => void, ms: number): unknown;
  /** Sends to the Mac app. Returns false when the socket is not open. */
  send(msg: ExtToApp): boolean;
  nextId(): string;
  /** Resolves false when no content script answered (chrome:// pages, Web Store). */
  showGuard(tabId: number, guard: Guard): Promise<boolean>;
  restorePage(tabId: number, url: string): void;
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
  muted?: boolean;
  active?: boolean;
}

interface Tab {
  id: number;
  windowId: number;
  url: string;
  title: string;
  audible: boolean;
  muted: boolean;
  info?: PageInfo;
  mediaPlaying: boolean;
  /** document.visibilityState of the top frame. */
  visible: boolean;
  /** Subject key of the last check sent for this tab. */
  checkedKey?: string;
  guard: Guard;
  guardKey?: string;
  decision?: Decision;
  checkMsgId?: string;
  readyWaitKey?: string;
  readyForcedKey?: string;
  fallback?: BlockPayload;
  guardReady?: boolean;
  requestId?: string;
}

export class Core {
  private tabs = new Map<number, Tab>();
  private activeByWindow = new Map<number, number>();
  private focusedWindow = WINDOW_NONE;
  private connected = false;
  private paired = false;
  private offline = false;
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
    this.forgetCheck(this.activeTabId());
    this.scheduleState();
    this.evaluate();
  }

  onActivated(tabId: number, windowId: number): void {
    this.activeByWindow.set(windowId, tabId);
    const t = this.tabs.get(tabId);
    if (t) t.windowId = windowId;
    if (windowId === this.focusedWindow) this.forgetCheck(tabId);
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
    this.tabs.delete(tabId);
    for (const [w, id] of this.activeByWindow) if (id === tabId) this.activeByWindow.delete(w);
    this.scheduleState();
  }

  onPage(tabId: number, windowId: number, info: PageInfo, mediaPlaying: boolean, visible = true): void {
    const t = this.tabs.get(tabId) ?? this.upsert({ id: tabId, windowId, url: info.url, title: info.title });
    t.info = info;
    t.mediaPlaying = mediaPlaying;
    t.visible = visible;
    this.scheduleState();
    this.evaluate();
  }

  onMedia(tabId: number, playing: boolean, visible?: boolean): void {
    const t = this.tabs.get(tabId);
    if (!t) return;
    if (t.mediaPlaying === playing && (visible === undefined || t.visible === visible)) return;
    t.mediaPlaying = playing;
    if (visible !== undefined) t.visible = visible;
    this.scheduleState();
    this.evaluate();
  }

  // ---- Mac app connection ----

  onConnected(paired: boolean): void {
    this.connected = true;
    this.paired = paired;
    this.forgetChecks();
    this.lastStateJson = null;
    if (!paired) for (const t of this.tabs.values()) this.release(t);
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
      this.forgetChecks();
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
    if (d.subject_key !== key || (d.reply_to && d.reply_to !== t.checkMsgId) || d.decision === "pending") return;
    t.decision = d;
    if (d.decision === "allow" || (d.decision === "challenge" && this.isAccepted(key, d.check_id))) {
      this.release(t);
      return;
    }
    const payload = this.blockPayload(t, d.decision, d);
    if (t.fallback) {
      if (
        payload.mode !== t.fallback.mode ||
        payload.reason !== t.fallback.reason ||
        payload.check_id !== t.fallback.check_id ||
        payload.request_id !== t.fallback.request_id ||
        payload.request_expires_at !== t.fallback.request_expires_at
      )
        this.env.openBlockPage(t.id, payload);
    } else {
      this.applyGuard(t, { mode: "restricted", payload: { ...payload, replaced: true } });
    }
  }

  // Safari can suspend the background script while a covered tab stays open.
  recoverGuard(tabId: number, guard: Guard): void {
    const t = this.tabs.get(tabId);
    if (!t || t.decision || guard.mode === "none" || this.offline) return;
    if (this.connected && !this.paired) return this.release(t);
    if (guard.mode === "restricted" && guard.payload.subject_key !== this.keyOf(t)) return;
    t.guard = guard;
    t.guardKey = this.keyOf(t);
    t.guardReady = true;
    this.evaluate();
  }

  private release(t: Tab): void {
    this.applyGuard(t, { mode: "none" });
    if (t.fallback) this.env.restorePage(t.id, t.fallback.url);
  }

  onRecheck(r: Recheck): void {
    for (const t of this.tabs.values()) {
      if (r.all || r.subject_keys?.includes(this.keyOf(t))) t.checkedKey = undefined;
    }
    this.evaluate();
  }

  trackRequest(tabId: number, key: string, id: string): void {
    const t = this.tabs.get(tabId);
    if (t && this.keyOf(t) === key) t.requestId = id;
  }

  onRequestApproved(id: string): void {
    for (const t of this.tabs.values()) {
      if (t.requestId === id || t.decision?.request_id === id) t.checkedKey = undefined;
    }
    this.evaluate();
  }

  onGuardReady(tabId: number, key: string): void {
    const t = this.tabs.get(tabId);
    if (t && t.guardKey === key) t.guardReady = true;
  }

  // ---- Kid choices ----

  restrictionFor(tabId: number): BlockPayload | undefined {
    const fallback = this.tabs.get(tabId)?.fallback;
    if (fallback) return fallback;
    const guard = this.guardFor(tabId);
    return guard.mode === "restricted" ? guard.payload : undefined;
  }

  onChallengeChoice(tabId: number, choice: "continue" | "go_back"): void {
    const t = this.tabs.get(tabId);
    const p = this.restrictionFor(tabId);
    if (!t || p?.mode !== "challenge") return;
    this.sendChallengeResponse(tabId, p.subject, p.check_id, choice);
    if (choice === "continue") {
      this.accept(p.subject_key, p.check_id);
      this.release(t);
    }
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
      t && t.url && (t.fallback || !this.isOwnPage(t.url))
        ? {
            tab_id: t.id,
            window_id: t.windowId,
            subject: this.subjectOf(t),
            media_playing: !t.fallback && !this.isGuarded(t) && (t.mediaPlaying || t.audible),
          }
        : null;
    const state: State = { type: "state", window_focused: this.windowFocused(), tab };
    const media = this.mediaTabs();
    if (media.length) state.media_tabs = media;
    return state;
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
        muted: !!s.muted,
        mediaPlaying: false,
        visible: true,
        guard: { mode: "none" },
      };
      this.tabs.set(s.id, t);
    }
    t.windowId = s.windowId;
    if (s.url !== undefined) {
      t.url = s.url;
      const prefix = this.ownUrlPrefix + "blocked.html#";
      const p = t.url.startsWith(prefix) ? decodeJson<BlockPayload>(t.url.slice(prefix.length)) : null;
      t.fallback =
        p &&
        (p.mode === "block" || p.mode === "challenge") &&
        typeof p.url === "string" &&
        /^(https?|chrome|edge|about):/.test(p.url) &&
        p.subject?.kind === "web" &&
        p.subject.url === canonicalUrl(p.url) &&
        p.subject_key === subjectKey(p.subject.url)
          ? p
          : undefined;
    }
    if (s.title !== undefined) t.title = s.title;
    if (s.audible !== undefined) t.audible = s.audible;
    if (s.muted !== undefined) t.muted = s.muted;
    return t;
  }

  private onKeyChange(t: Tab): void {
    t.readyWaitKey = undefined;
    t.readyForcedKey = undefined;
    // A page report for the new URL may come first (SPA navigation); its media state is current.
    if (!this.matchingInfo(t)) t.mediaPlaying = false;
    t.requestId = undefined;
    t.decision = undefined;
    t.checkMsgId = undefined;
    t.checkedKey = undefined;
  }

  private activeTabId(): number | undefined {
    return this.focusedWindow === WINDOW_NONE ? undefined : this.activeByWindow.get(this.focusedWindow);
  }

  private isOwnPage(url: string): boolean {
    return url.startsWith(this.ownUrlPrefix);
  }

  private keyOf(t: Tab): string {
    return t.fallback?.subject_key ?? subjectKey(canonicalUrl(t.url));
  }

  private matchingInfo(t: Tab): PageInfo | undefined {
    return t.info && canonicalUrl(t.info.url) === canonicalUrl(t.url) ? t.info : undefined;
  }

  private subjectOf(t: Tab): WebSubject {
    if (t.fallback) return t.fallback.subject;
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

  /**
   * Tabs that play media but are not the active tab of the focused window (any window, any tab).
   * A tab with a guard is not listed: its media is paused.
   */
  private mediaTabs(): MediaTab[] {
    const active = this.activeTabId();
    const out: MediaTab[] = [];
    for (const t of this.tabs.values()) {
      if (t.id === active || !this.playsMedia(t) || this.isGuarded(t)) continue;
      out.push({ tab_id: t.id, window_id: t.windowId, subject: this.subjectOf(t) });
    }
    return out;
  }

  /** Sound the kid can hear, or video the kid can see. Muted video in a hidden page does not count. */
  private playsMedia(t: Tab): boolean {
    if (!isWebUrl(t.url)) return false;
    return (t.audible && !t.muted) || (t.mediaPlaying && t.visible);
  }

  private isGuarded(t: Tab): boolean {
    return t.guard.mode !== "none" && t.guardKey === this.keyOf(t);
  }

  private forgetCheck(tabId: number | undefined): void {
    const t = tabId === undefined ? undefined : this.tabs.get(tabId);
    if (t) t.checkedKey = undefined;
  }

  private forgetChecks(): void {
    for (const t of this.tabs.values()) t.checkedKey = undefined;
  }

  /** Checks the active tab of the focused window, tabs that play media, and covered tabs whose subject changed. */
  private evaluate(): void {
    const active = this.activeTabId();
    for (const t of this.tabs.values()) {
      if (t.id === active || this.playsMedia(t) || t.guard.mode !== "none" || t.fallback) this.evaluateTab(t);
    }
  }

  private evaluateTab(t: Tab): void {
    // about:blank is the start state of new tabs and popups: nothing to decide.
    if (!t.url || t.url === "about:blank" || (this.isOwnPage(t.url) && !t.fallback)) return;
    const key = this.keyOf(t);
    if (t.checkedKey === key) return;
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
    t.checkedKey = key;
    t.checkMsgId = msgId;
  }

  private applyGuard(t: Tab, guard: Guard): void {
    if (
      t.guard.mode !== "restricted" ||
      guard.mode !== "restricted" ||
      JSON.stringify(t.guard.payload) !== JSON.stringify(guard.payload)
    )
      t.guardReady = false;
    t.guard = guard;
    t.guardKey = this.keyOf(t);
    this.scheduleState();
    if (this.offline && isWebUrl(t.url)) return;
    void this.env.showGuard(t.id, guard).then((shown) => {
      if (guard.mode !== "restricted") return;
      const fallback = () => {
        if (
          this.tabs.get(t.id) === t &&
          t.guard === guard &&
          this.keyOf(t) === guard.payload.subject_key &&
          !t.fallback &&
          !t.guardReady
        ) {
          this.env.openBlockPage(t.id, guard.payload);
        }
      };
      // Some sites prevent the extension frame from loading.
      if (!shown) fallback();
      else if (!t.guardReady) this.env.setTimeout(fallback, 2500);
    });
  }

  private blockPayload(t: Tab, mode: "block" | "challenge", d: Decision): Omit<BlockPayload, "replaced"> {
    const p: Omit<BlockPayload, "replaced"> = {
      mode,
      url: t.fallback?.url ?? t.url,
      subject_key: d.subject_key,
      subject: this.subjectOf(t),
    };
    p.reason =
      d.reason?.trim() ||
      (d.source === "default"
        ? "Guardian could not check this page."
        : mode === "block"
          ? "Your family rules limit access to this page."
          : "Your family rules ask you to check before you continue.");
    if (d.check_id) p.check_id = d.check_id;
    if (d.request_id) p.request_id = d.request_id;
    if (d.request_expires_at) p.request_expires_at = d.request_expires_at;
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
    this.accepted.set(this.acceptKey(key, checkId), now + (checkId ? ACCEPT_MS : OFFLINE_ACCEPT_MS));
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
