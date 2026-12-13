// In-page guard: block, challenge and offline states in a closed shadow root.
// It blocks input to the page and comes back if page scripts remove it.
import { encodeJson } from "../shared/b64";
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
iframe {
  display:block;
  width:100%;
  height:100%;
  border:0;
  background:var(--bg);
}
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
@keyframes pc-fade { from { opacity: 0; } }
@keyframes pc-rise { from { opacity: 0; transform: translateY(10px) scale(0.97); } }
@media (prefers-reduced-motion: reduce) {
  .veil, .card { animation: none; }
}
`;

const HOST_TAG = "pc-guard";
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

export class Overlay {
  private host: HTMLElement | null = null;
  private root: ShadowRoot | null = null;
  private guard: Guard = { mode: "none" };
  private observer: MutationObserver | null = null;
  private checkTimer: ReturnType<typeof setInterval> | undefined;
  private paused = new Set<HTMLMediaElement>();

  constructor() {
    const block = (e: Event) => {
      if (!this.active() || e.target === this.host) return;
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
        if (this.active() && e.target !== this.host) this.focusPrimary();
      },
      true,
    );
    document.addEventListener(
      "play",
      (e) => {
        if (this.active() && e.target instanceof HTMLMediaElement) this.pause(e.target);
      },
      true,
    );
    document.addEventListener("fullscreenchange", () => {
      if (this.active() && document.fullscreenElement) {
        void document.exitFullscreen().catch(() => undefined);
        this.raise();
      }
    });
  }

  current(): Guard {
    return this.guard;
  }

  active(): boolean {
    return this.guard.mode !== "none";
  }

  show(guard: Guard): void {
    const prev = this.guard;
    this.guard = guard;
    if (guard.mode === "none") {
      this.teardown();
      this.resume();
      this.paused.clear();
      return;
    }
    if (JSON.stringify(prev) === JSON.stringify(guard) && this.host?.isConnected) return;
    if (guard.mode === "offline") loadFont();
    this.mount();
    this.render();
    this.pauseAll();
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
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
    if (host.parentNode !== document.documentElement) {
      document.documentElement.appendChild(host);
      this.observer?.observe(document.documentElement, { childList: true });
    }
    for (const a of Array.from(host.attributes)) {
      if (a.name !== "popover") host.removeAttribute(a.name);
    }
    if (host.getAttribute("popover") !== "manual") host.setAttribute("popover", "manual");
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
      this.root?.replaceChildren();
    }
  }

  private render(): void {
    const root = this.root;
    if (!root) return;
    const g = this.guard;
    if (g.mode === "restricted") {
      // The extension frame isolates parent requests and keyboard input from the site.
      const frame = document.createElement("iframe");
      frame.title = "Guardian";
      frame.src = ext.runtime.getURL("blocked.html#" + encodeJson(g.payload));
      frame.addEventListener("load", () => frame.contentWindow?.focus());
      const style = document.createElement("style");
      style.textContent = CSS;
      root.replaceChildren(style, frame);
    } else if (g.mode === "offline") {
      root.innerHTML = `<style>${CSS}</style><div class="veil"><div class="card" role="alertdialog" aria-modal="true" aria-labelledby="t">
        <div class="orb off">${ICONS.power}</div>
        <h1 id="t">Guardian is not running</h1>
      </div></div>`;
    }
    this.focusPrimary();
  }

  private focusPrimary(): void {
    const frame = this.root?.querySelector("iframe");
    if (frame) frame.focus({ preventScroll: true });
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
