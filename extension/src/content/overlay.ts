// In-page guard: pending, challenge and offline states in a closed shadow root.
// It blocks input to the page and comes back if page scripts remove it.
import { ext } from "../shared/browser";
import type { Guard } from "../shared/messages";
import { FONT_FAMILY, FONT_FILE, ICONS, themeCss } from "../ui/theme";

const CSS = `
${themeCss(":host")}
:host {
  all: initial !important;
  position: fixed !important;
  inset: 0 !important;
  width: 100vw !important;
  height: 100vh !important;
  max-width: none !important;
  max-height: none !important;
  margin: 0 !important;
  padding: 0 !important;
  border: 0 !important;
  background: transparent !important;
  overflow: hidden !important;
  z-index: 2147483647 !important;
  display: block !important;
  visibility: visible !important;
  opacity: 1 !important;
  pointer-events: auto !important;
}
:host([data-passthrough]) {
  pointer-events: none !important;
}
* { box-sizing: border-box; }
.veil {
  position: absolute;
  inset: 0;
  font-family: var(--body);
  color: var(--ink);
  -webkit-font-smoothing: antialiased;
  text-rendering: optimizeLegibility;
  background: var(--bg-veil);
  backdrop-filter: blur(30px) saturate(1.3);
  -webkit-backdrop-filter: blur(30px) saturate(1.3);
  display: grid;
  place-items: center;
  padding: 24px;
  animation: pc-fade 220ms ease-out both;
}
.corner {
  position: absolute;
  top: 16px;
  right: 16px;
  pointer-events: none;
  font-family: var(--body);
  color: var(--ink);
  -webkit-font-smoothing: antialiased;
  text-rendering: optimizeLegibility;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  max-width: min(320px, calc(100vw - 32px));
  padding: 10px 14px;
  border-radius: 999px;
  background: var(--card);
  border: 1px solid var(--card-edge);
  box-shadow: var(--shadow);
  font: 600 13.5px/1.3 var(--body);
  color: var(--ink);
  --spin-size: 16px;
  animation: pc-rise 220ms cubic-bezier(0.2, 0.9, 0.25, 1.1) both;
}
.pill.compact {
  width: 40px;
  height: 40px;
  padding: 0;
  justify-content: center;
}
.pill .check {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--ok);
  color: #fff;
  flex: none;
  display: grid;
  place-items: center;
}
.pill .check svg { width: 12px; height: 12px; }
.card {
  width: min(400px, 100%);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 18px;
  padding: 34px 28px 24px;
  border-radius: 26px;
  background: var(--card);
  border: 1px solid var(--card-edge);
  box-shadow: var(--shadow);
  text-align: center;
  animation: pc-rise 320ms cubic-bezier(0.2, 0.9, 0.25, 1.1) both;
}
.card h1 { margin-top: 4px; }
.card .actions { margin-top: 6px; }
.stack { display: grid; gap: 10px; justify-items: center; width: 100%; }
.waiting {
  width: 64px;
  height: 64px;
  border-radius: 20px;
  display: grid;
  place-items: center;
  background: var(--card);
  border: 1px solid var(--card-edge);
  box-shadow: var(--shadow);
  --spin-size: 24px;
  animation: pc-fade 200ms ease-out both;
}
@keyframes pc-fade { from { opacity: 0; } }
@keyframes pc-rise { from { opacity: 0; transform: translateY(10px) scale(0.97); } }
@media (prefers-reduced-motion: reduce) {
  .veil, .card, .waiting { animation: none; }
}
`;

const HOST_TAG = "pc-guard";
const NOTICE_TAG = "pc-notice";
const NOTICE_MS = 4500;

export interface OverlayCallbacks {
  onChoice(choice: "continue" | "go_back"): void;
}

let fontLoaded = false;
function loadFont(): void {
  if (fontLoaded) return;
  fontLoaded = true;
  try {
    const face = new FontFace(FONT_FAMILY, `url("${ext.runtime.getURL(FONT_FILE)}")`, { weight: "200 1000" });
    document.fonts.add(face);
    void face.load().catch(() => undefined);
  } catch {
    // The system font is the fallback.
  }
}

function esc(s: string): string {
  return s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

export class Overlay {
  private host: HTMLElement | null = null;
  private root: ShadowRoot | null = null;
  private noticeHost: HTMLElement | null = null;
  private noticeRoot: ShadowRoot | null = null;
  private noticeTimer: ReturnType<typeof setTimeout> | undefined;
  private guard: Guard = { mode: "none" };
  private observer: MutationObserver | null = null;
  private checkTimer: ReturnType<typeof setInterval> | undefined;
  private paused = new Set<HTMLMediaElement>();

  constructor(private cb: OverlayCallbacks) {
    const block = (e: Event) => {
      if (!this.blocksPage() || e.target === this.host) return;
      e.stopImmediatePropagation();
      // Keep browser shortcuts (Cmd+L, Cmd+[) working.
      if (!(e instanceof KeyboardEvent && (e.metaKey || e.ctrlKey))) e.preventDefault();
    };
    for (const type of [
      "keydown",
      "keyup",
      "keypress",
      "wheel",
      "mousewheel",
      "touchmove",
      "pointerdown",
      "mousedown",
      "click",
      "dblclick",
      "contextmenu",
    ]) {
      window.addEventListener(type, block, { capture: true, passive: false });
    }
    window.addEventListener(
      "focusin",
      (e) => {
        if (this.blocksPage() && e.target !== this.host) this.focusPrimary();
      },
      true,
    );
    document.addEventListener(
      "play",
      (e) => {
        if (this.blocksPage() && e.target instanceof HTMLMediaElement) this.pause(e.target);
      },
      true,
    );
    document.addEventListener("fullscreenchange", () => {
      if (this.blocksPage() && document.fullscreenElement) {
        void document.exitFullscreen().catch(() => undefined);
        this.raise();
      }
    });
  }

  active(): boolean {
    return this.guard.mode !== "none";
  }

  private blocksPage(): boolean {
    return this.guard.mode === "challenge" || this.guard.mode === "offline";
  }

  mode(): Guard["mode"] {
    return this.guard.mode;
  }

  showNotice(text: string): void {
    const trimmed = text.trim();
    if (!trimmed) return;
    loadFont();
    clearTimeout(this.noticeTimer);
    if (!this.noticeHost) {
      this.noticeHost = document.createElement(NOTICE_TAG);
      this.noticeRoot = this.noticeHost.attachShadow({ mode: "closed" });
      this.noticeHost.setAttribute("popover", "manual");
      this.noticeHost.setAttribute("data-passthrough", "");
    }
    if (this.noticeHost.parentNode !== document.documentElement) {
      document.documentElement.appendChild(this.noticeHost);
    }
    this.noticeRoot!.innerHTML = `<style>${CSS}</style><div class="corner"><div class="pill" role="status"><span class="check">${ICONS.check}</span><span>${esc(trimmed)}</span></div></div>`;
    try {
      if (this.noticeHost.matches(":popover-open")) this.noticeHost.hidePopover();
      this.noticeHost.showPopover();
    } catch {
      // Ignore.
    }
    this.noticeTimer = setTimeout(() => this.clearNotice(), NOTICE_MS);
  }

  clearNotice(): void {
    clearTimeout(this.noticeTimer);
    this.noticeTimer = undefined;
    const h = this.noticeHost;
    if (h) {
      try {
        if (h.matches(":popover-open")) h.hidePopover();
      } catch {
        // Ignore.
      }
      h.remove();
    }
  }

  show(guard: Guard): void {
    const prev = this.guard;
    this.guard = guard;
    if (guard.mode === "none") {
      this.teardown();
      // Resume media this overlay paused, so a short check does not stop a video.
      if (prev.mode === "pending" || prev.mode === "challenge") this.resume();
      this.paused.clear();
      return;
    }
    if (this.blocksPage()) this.clearNotice();
    if (JSON.stringify(prev) === JSON.stringify(guard) && this.host?.isConnected) return;
    loadFont();
    this.mount();
    this.render();
    if (this.blocksPage()) {
      this.pauseAll();
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
    }
  }

  private mount(): void {
    if (!this.host) {
      this.host = document.createElement(HOST_TAG);
      this.root = this.host.attachShadow({ mode: "closed" });
      this.host.setAttribute("popover", "manual");
      this.observer = new MutationObserver(() => this.ensureAttached());
    }
    this.ensureAttached();
    this.observer?.observe(document.documentElement, { childList: true });
    this.observer?.observe(this.host, { attributes: true });
    clearInterval(this.checkTimer);
    this.checkTimer = setInterval(() => this.ensureAttached(), 1000);
  }

  /** Re-adds the host if a page script removed or changed it. */
  private ensureAttached(): void {
    const host = this.host;
    if (!host || !this.active()) return;
    if (host.parentNode !== document.documentElement || host.nextSibling) {
      document.documentElement.appendChild(host);
      this.observer?.observe(document.documentElement, { childList: true });
    }
    for (const a of Array.from(host.attributes)) {
      if (a.name !== "popover" && a.name !== "data-passthrough") host.removeAttribute(a.name);
    }
    if (host.getAttribute("popover") !== "manual") host.setAttribute("popover", "manual");
    if (this.blocksPage()) host.removeAttribute("data-passthrough");
    else if (!host.hasAttribute("data-passthrough")) host.setAttribute("data-passthrough", "");
    if (!this.isOpen()) this.raise();
  }

  private isOpen(): boolean {
    try {
      return !!this.host?.matches(":popover-open");
    } catch {
      return true;
    }
  }

  /** The top layer keeps the overlay above page z-indexes and fullscreen elements. */
  private raise(): void {
    const host = this.host;
    if (!host?.isConnected) return;
    try {
      if (host.matches(":popover-open")) host.hidePopover();
      host.showPopover();
    } catch {
      // popover is not supported: the fixed position and max z-index still apply.
    }
  }

  private teardown(): void {
    clearInterval(this.checkTimer);
    this.observer?.disconnect();
    const host = this.host;
    if (host) {
      try {
        if (host.matches(":popover-open")) host.hidePopover();
      } catch {
        // Ignore.
      }
      host.remove();
    }
  }

  private render(): void {
    const root = this.root;
    if (!root) return;
    const g = this.guard;
    let body = "";
    if (g.mode === "pending") {
      body = `<div class="corner"><div class="pill compact" role="status" aria-label="Checking"><div class="spinner"></div></div></div>`;
    } else if (g.mode === "offline") {
      body = `<div class="veil"><div class="card" role="alertdialog" aria-modal="true" aria-labelledby="t">
        <div class="orb off">${ICONS.power}</div>
        <h1 id="t">Guardian is not running</h1>
      </div></div>`;
    } else if (g.mode === "challenge") {
      body = `<div class="veil"><div class="card" role="alertdialog" aria-modal="true" aria-labelledby="t">
        <div class="orb">${ICONS.question}</div>
        <h1 id="t">Do you really want to open this?</h1>
        <div class="stack">
          <div class="subject">${g.title ? `<div class="title">${esc(g.title)}</div>` : ""}<div class="host">${esc(g.host)}</div></div>
          ${g.reason ? `<p class="reason">${esc(g.reason)}</p>` : ""}
        </div>
        <p class="note">If you continue, your parents will be told.</p>
        <div class="actions">
          <button class="secondary" data-choice="continue">Continue</button>
          <button class="primary" data-choice="go_back">Go back</button>
        </div>
      </div></div>`;
    }
    root.innerHTML = `<style>${CSS}</style>${body}`;
    // Focus rings only after keyboard navigation, not on the first programmatic focus.
    root.firstElementChild?.nextElementSibling?.addEventListener("keydown", (e) => {
      if ((e as KeyboardEvent).key === "Tab") (e.currentTarget as HTMLElement).classList.add("kbd");
    });
    for (const b of Array.from(root.querySelectorAll<HTMLButtonElement>("button[data-choice]"))) {
      b.addEventListener("click", () => {
        const choice = b.dataset.choice as "continue" | "go_back";
        for (const x of Array.from(root.querySelectorAll("button"))) x.disabled = true;
        this.cb.onChoice(choice);
      });
    }
    if (this.blocksPage()) this.focusPrimary();
  }

  private focusPrimary(): void {
    const btn = this.root?.querySelector<HTMLButtonElement>("button.primary");
    if (btn) btn.focus({ preventScroll: true });
    else if (document.activeElement instanceof HTMLElement && document.activeElement !== this.host) {
      document.activeElement.blur();
    }
  }

  private pause(m: HTMLMediaElement): void {
    if (!m.paused) {
      this.paused.add(m);
      m.pause();
    }
  }

  private pauseAll(): void {
    for (const m of Array.from(document.querySelectorAll<HTMLMediaElement>("video, audio"))) this.pause(m);
  }

  private resume(): void {
    for (const m of this.paused) if (m.isConnected) void m.play().catch(() => undefined);
  }
}
