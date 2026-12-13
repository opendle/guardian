// Content script (all frames). Top frame: page metadata, media state, guard overlay.
// Sub frames: only pause media while a guard is shown.
import { ext } from "../shared/browser";
import type { Guard, ToBackground, ToContent } from "../shared/messages";
import { extractPage, isYouTubeHost, type YouTubeLive } from "./extract";
import { Overlay } from "./overlay";

const DISPOSE_EVENT = "pc-content-dispose";
const isTop = window === window.top;

function send(msg: ToBackground): Promise<unknown> {
  try {
    return Promise.resolve(ext.runtime.sendMessage(msg)).catch(() => undefined);
  } catch {
    // Extension context invalidated (extension reloaded): stop this instance.
    dispose();
    return Promise.resolve(undefined);
  }
}

// A reload or update injects a new instance; the old one must stop (its runtime is gone).
document.dispatchEvent(new CustomEvent(DISPOSE_EVENT));
const disposers: (() => void)[] = [];
function dispose(): void {
  for (const d of disposers.splice(0)) d();
}
document.addEventListener(DISPOSE_EVENT, dispose, { once: true });

if (isTop) startTop();
else startFrame();

function startFrame(): void {
  let guarded = false;
  const paused = new Set<HTMLMediaElement>();
  const pause = (m: HTMLMediaElement) => {
    if (!m.paused) {
      paused.add(m);
      m.pause();
    }
  };
  const onPlay = (e: Event) => {
    if (guarded && e.target instanceof HTMLMediaElement) pause(e.target);
  };
  document.addEventListener("play", onPlay, true);
  const onMsg = (msg: ToContent) => {
    if (msg.type !== "guard") return;
    guarded = msg.guard.mode !== "none";
    if (guarded) for (const m of document.querySelectorAll<HTMLMediaElement>("video, audio")) pause(m);
    else {
      for (const m of paused) if (m.isConnected) void m.play().catch(() => undefined);
      paused.clear();
    }
  };
  ext.runtime.onMessage.addListener(onMsg);
  void send({ type: "guard?" }).then((g) => {
    if (g && typeof g === "object" && "mode" in g) onMsg({ type: "guard", guard: g as Guard });
  });
  disposers.push(() => {
    document.removeEventListener("play", onPlay, true);
    ext.runtime.onMessage.removeListener(onMsg);
  });
}

function startTop(): void {
  const overlay = new Overlay();
  disposers.push(() => overlay.show({ mode: "none" }));

  const applyGuard = (g: Guard) => overlay.show(g);

  // ---- Metadata ----
  const youtube = isYouTubeHost(location.hostname);
  let ytLive: YouTubeLive | undefined;
  let lastJson = "";
  let lastHref = location.href;
  let lastTitle = "";
  let reportTimer: ReturnType<typeof setTimeout> | undefined;
  let ytPoll: ReturnType<typeof setInterval> | undefined;

  const mediaPlaying = () =>
    Array.from(document.querySelectorAll<HTMLMediaElement>("video, audio")).some(
      (m) => !m.paused && !m.ended && m.readyState > 2,
    );

  function report(force = false): void {
    if (document.readyState === "loading") return;
    const info = extractPage(document, location.href, ytLive);
    const json = JSON.stringify(info);
    if (!force && json === lastJson) return;
    lastJson = json;
    void send({ type: "page", info, media_playing: mediaPlaying(), visible: visible() });
    if (youtube && !info.complete) askYouTube();
  }

  function schedule(delay = 120): void {
    clearTimeout(reportTimer);
    reportTimer = setTimeout(() => report(), delay);
  }

  /** YouTube fills player data a bit after navigation: ask again for up to 2 s. */
  function askYouTube(): void {
    if (ytPoll) return;
    let n = 0;
    ytPoll = setInterval(() => {
      document.dispatchEvent(new CustomEvent("pc-yt-request"));
      if (++n >= 8) {
        clearInterval(ytPoll);
        ytPoll = undefined;
      }
    }, 250);
    document.dispatchEvent(new CustomEvent("pc-yt-request"));
  }

  const onYtData = (e: Event) => {
    const detail = (e as CustomEvent<unknown>).detail;
    if (typeof detail !== "string") return;
    try {
      ytLive = JSON.parse(detail) as YouTubeLive;
    } catch {
      return;
    }
    schedule(0);
  };
  if (youtube) document.addEventListener("pc-yt-data", onYtData);

  // Cheap poll: SPA navigations and title changes without a reliable event.
  const poll = setInterval(() => {
    if (location.href !== lastHref) {
      lastHref = location.href;
      ytLive = undefined;
      if (youtube) askYouTube();
      schedule();
    } else if (document.title !== lastTitle) {
      lastTitle = document.title;
      schedule();
    }
  }, 500);

  // ---- Media ----
  // Visible matters for background tabs: a playing video counts only if the kid can see it.
  const visible = () => document.visibilityState === "visible";
  let lastPlaying = false;
  let lastVisible = visible();
  const onMedia = () => {
    const playing = mediaPlaying();
    const vis = visible();
    if (playing === lastPlaying && vis === lastVisible) return;
    lastPlaying = playing;
    lastVisible = vis;
    void send({ type: "media", playing, visible: vis });
  };
  const mediaEvents = ["playing", "pause", "ended", "emptied"];
  for (const t of mediaEvents) document.addEventListener(t, onMedia, true);
  document.addEventListener("visibilitychange", onMedia);

  const onReady = () => schedule(0);
  const onPop = () => schedule();
  document.addEventListener("DOMContentLoaded", onReady);
  window.addEventListener("load", onReady);
  window.addEventListener("popstate", onPop);
  if (document.readyState !== "loading") schedule(0);

  // ---- Background messages ----
  const onMsg = (msg: ToContent, _sender: chrome.runtime.MessageSender, reply: (r: unknown) => void) => {
    switch (msg.type) {
      case "current_guard":
        reply(overlay.current());
        return;
      case "guard":
        applyGuard(msg.guard);
        reply(true);
        return;
      case "go_back":
        if (history.length > 1) history.back();
        else void send({ type: "close_tab" });
        reply(true);
        return;
      case "refresh":
        if (youtube) askYouTube();
        report(true);
        reply(true);
        return;
    }
  };
  ext.runtime.onMessage.addListener(onMsg);

  void send({ type: "guard?" }).then((g) => {
    if (g && typeof g === "object" && "mode" in g) applyGuard(g as Guard);
  });

  disposers.push(() => {
    clearInterval(poll);
    clearInterval(ytPoll);
    clearTimeout(reportTimer);
    ext.runtime.onMessage.removeListener(onMsg);
    document.removeEventListener("pc-yt-data", onYtData);
    for (const t of mediaEvents) document.removeEventListener(t, onMedia, true);
    document.removeEventListener("visibilitychange", onMedia);
    document.removeEventListener("DOMContentLoaded", onReady);
    window.removeEventListener("load", onReady);
    window.removeEventListener("popstate", onPop);
  });
}
