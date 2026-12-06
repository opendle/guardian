// blocked.html: block page with "Ask a parent", and the challenge for pages without content scripts.
import { decodeJson } from "../shared/b64";
import { ext, sessionArea, sessionAreaName } from "../shared/browser";
import { displayHost, displayTitle } from "../shared/display";
import { requestKey, type AccessRequestResult, type BlockPayload, type ToBackground } from "../shared/messages";
import type { RequestStatus } from "../shared/protocol";
import { ICONS, themeCss } from "../ui/theme";

const CSS = `
${themeCss(":root")}
@font-face {
  font-family: "PC Rounded";
  src: url("fonts/nunito.woff2") format("woff2");
  font-weight: 200 1000;
  font-display: swap;
}
* { box-sizing: border-box; }
html, body { height: 100%; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font-family: var(--body);
  -webkit-font-smoothing: antialiased;
}
body::before {
  content: "";
  position: fixed;
  inset: -20vh -10vw auto;
  height: 70vh;
  background: radial-gradient(closest-side, var(--orb-glow), transparent);
  opacity: 0.55;
  pointer-events: none;
}
main {
  position: relative;
  min-height: 100%;
  display: grid;
  justify-items: center;
  align-content: start;
  padding: clamp(48px, 17vh, 180px) 20px 64px;
}
.column {
  width: min(420px, 100%);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 20px;
  text-align: center;
  --orb-size: 96px;
  --h1-size: 32px;
  animation: pc-rise 420ms cubic-bezier(0.2, 0.9, 0.25, 1.05) both;
}
.column h1 { margin-top: 10px; }
.stack { display: grid; gap: 12px; justify-items: center; width: 100%; }
.reason { font-size: 16px; }
.panel { width: 100%; display: grid; gap: 12px; margin-top: 8px; }
textarea {
  width: 100%;
  min-height: 96px;
  max-height: 40vh;
  field-sizing: content;
  resize: none;
  padding: 13px 15px;
  border-radius: 14px;
  border: 1px solid var(--line);
  background: var(--card);
  color: var(--ink);
  font: 15px/1.45 var(--body);
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04);
  outline: none;
  transition: border-color 120ms ease, box-shadow 120ms ease;
}
textarea::placeholder { color: var(--ink-2); opacity: 0.8; }
textarea:focus { border-color: color-mix(in srgb, var(--accent) 60%, transparent); box-shadow: 0 0 0 4px var(--quiet); }
.status {
  justify-self: center;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  height: 44px;
  padding: 0 18px 0 14px;
  border-radius: 22px;
  background: var(--card);
  border: 1px solid var(--line);
  font: 600 15px/1 var(--body);
  color: var(--ink);
  animation: pc-fade 200ms ease-out both;
}
.status .dot { width: 22px; height: 22px; border-radius: 50%; display: grid; place-items: center; color: #fff; }
.status .dot svg { width: 14px; height: 14px; }
.status.ok .dot { background: var(--ok); }
.status.no .dot { background: var(--no); }
.status.no .dot::after { content: ""; width: 10px; height: 2.6px; border-radius: 2px; background: #fff; }
@keyframes pc-fade { from { opacity: 0; } }
@keyframes pc-rise { from { opacity: 0; transform: translateY(12px); } }
@media (prefers-reduced-motion: reduce) { .column, .status { animation: none; } }
`;

type View =
  { kind: "idle" } | { kind: "compose" } | { kind: "sending" } | { kind: "status"; status: RequestStatus | "error" };

const style = document.createElement("style");
style.textContent = CSS;
document.head.appendChild(style);

const payload = decodeJson<BlockPayload>(location.hash.slice(1));
const storeKey = payload ? `pc-request:${payload.subject_key}` : "";
/** Request ID of a send with no answer yet: a retry reuses it, so the parent gets one request. */
const attemptKey = payload ? `pc-attempt:${payload.subject_key}` : "";
let view: View = { kind: "idle" };
let requestId: string | null = null;
let expiryTimer: ReturnType<typeof setTimeout> | undefined;
let draft = "";

function send(msg: ToBackground): Promise<unknown> {
  return Promise.resolve(ext.runtime.sendMessage(msg)).catch(() => undefined);
}

function esc(s: string): string {
  return s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

async function goBack(): Promise<void> {
  // Without "replaced", the blocked page is still the previous history entry.
  const steps = payload?.replaced === false ? 2 : 1;
  if (history.length > steps) history.go(-steps);
  else await send({ type: "close_tab" });
}

async function openOriginal(): Promise<void> {
  if (!payload) return;
  if (/^https?:/.test(payload.url)) {
    location.replace(payload.url);
    return;
  }
  const tab = await ext.tabs.getCurrent().catch(() => undefined);
  if (tab?.id !== undefined) await ext.tabs.update(tab.id, { url: payload.url }).catch(() => undefined);
}

function statusHtml(status: RequestStatus | "error"): string {
  switch (status) {
    case "pending":
      return `<div class="status" role="status"><div class="spinner"></div>Waiting for a parent</div>`;
    case "approved":
      return `<div class="status ok" role="status"><div class="dot">${ICONS.check}</div>Approved</div>`;
    case "denied":
      return `<div class="status no" role="status"><div class="dot"></div>A parent said no</div>`;
    case "expired":
      return `<div class="status no" role="status"><div class="dot"></div>No answer</div>`;
    case "error":
      return `<div class="status no" role="status"><div class="dot"></div>Could not send</div>`;
  }
}

function actionsHtml(): string {
  const back = (cls: string) => `<button class="${cls}" data-act="back">Go back</button>`;
  switch (view.kind) {
    case "idle":
      return `<div class="actions">${back("secondary")}<button class="primary" data-act="ask">Ask a parent</button></div>`;
    case "compose":
    case "sending": {
      const busy = view.kind === "sending" ? " disabled" : "";
      return `<div class="panel">
        <textarea id="msg" maxlength="300" placeholder="Add a message"${busy}>${esc(draft)}</textarea>
        <div class="actions"><button class="secondary" data-act="cancel"${busy}>Cancel</button><button class="primary" data-act="send"${busy}>Send</button></div>
      </div>`;
    }
    case "status": {
      const s = view.status;
      const again = s === "expired" || s === "error" ? `<button class="primary" data-act="ask">Ask again</button>` : "";
      const buttons =
        s === "approved" ? "" : `<div class="actions">${back(again ? "secondary" : "primary")}${again}</div>`;
      return `<div class="panel">${statusHtml(s)}${buttons}</div>`;
    }
  }
}

function render(): void {
  const main = document.getElementById("app");
  if (!main) return;
  const challenge = payload?.mode === "challenge";
  const title = payload ? displayTitle(payload.subject) : "";
  const host = payload ? displayHost(payload.url) : "";
  document.title = host || "Blocked";

  const subject = payload
    ? `<div class="subject">${title ? `<div class="title">${esc(title)}</div>` : ""}<div class="host">${esc(host)}</div></div>`
    : "";
  const reason = payload?.reason ? `<p class="reason">${esc(payload.reason)}</p>` : "";

  if (challenge) {
    main.innerHTML = `<div class="column">
      <div class="orb">${ICONS.question}</div>
      <h1>Do you really want to open this?</h1>
      <div class="stack">${subject}${reason}</div>
      <p class="note">If you continue, your parents will be told.</p>
      <div class="actions"><button class="secondary" data-act="continue">Continue</button><button class="primary" data-act="back">Go back</button></div>
    </div>`;
  } else {
    main.innerHTML = `<div class="column">
      <div class="orb">${ICONS.pause}</div>
      <h1>This page is blocked</h1>
      <div class="stack">${subject}${reason}</div>
      ${actionsHtml()}
    </div>`;
  }
  // Keep the entrance animation for the first render only.
  if (main.dataset.shown) main.querySelector<HTMLElement>(".column")?.style.setProperty("animation", "none");
  main.dataset.shown = "1";

  const msg = main.querySelector<HTMLTextAreaElement>("#msg");
  if (msg) {
    msg.addEventListener("input", () => (draft = msg.value));
    msg.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void ask();
    });
    if (view.kind === "compose") msg.focus();
  }
  for (const b of Array.from(main.querySelectorAll<HTMLButtonElement>("button[data-act]"))) {
    b.addEventListener("click", () => void onAction(b.dataset.act ?? ""));
  }
}

async function onAction(act: string): Promise<void> {
  switch (act) {
    case "back":
      if (payload?.mode === "challenge") void send({ type: "block_choice", payload, choice: "go_back" });
      await goBack();
      break;
    case "continue":
      if (!payload) return;
      await send({ type: "block_choice", payload, choice: "continue" });
      await openOriginal();
      break;
    case "ask":
      view = { kind: "compose" };
      render();
      break;
    case "cancel":
      view = { kind: "idle" };
      render();
      break;
    case "send":
      await ask();
      break;
  }
}

async function ask(): Promise<void> {
  if (!payload || view.kind === "sending") return;
  view = { kind: "sending" };
  render();
  const message = draft.trim();
  const attempt = sessionStorage.getItem(attemptKey) ?? crypto.randomUUID();
  sessionStorage.setItem(attemptKey, attempt);
  const res = (await send({
    type: "access_request",
    payload,
    request_id: attempt,
    ...(message ? { message } : {}),
  })) as AccessRequestResult | undefined;
  if (!res?.ok) {
    setStatus("error");
    return;
  }
  sessionStorage.removeItem(attemptKey);
  requestId = res.request_id;
  sessionStorage.setItem(storeKey, JSON.stringify({ request_id: res.request_id, expires_at: res.expires_at }));
  armExpiry(res.expires_at);
  setStatus(res.status);
}

function armExpiry(expiresAt: string): void {
  clearTimeout(expiryTimer);
  const ms = Date.parse(expiresAt) - Date.now();
  if (Number.isFinite(ms)) {
    expiryTimer = setTimeout(
      () => view.kind === "status" && view.status === "pending" && setStatus("expired"),
      Math.max(0, Math.min(ms, 2 ** 31 - 1)),
    );
  }
}

function setStatus(status: RequestStatus | "error"): void {
  view = { kind: "status", status };
  render();
  if (status === "approved") {
    sessionStorage.removeItem(storeKey);
    setTimeout(() => void openOriginal(), 700);
  }
}

// Focus rings only after keyboard navigation.
document.addEventListener("keydown", (e) => e.key === "Tab" && document.documentElement.classList.add("kbd"));

ext.storage.onChanged.addListener((changes, area) => {
  if (area !== sessionAreaName() || !requestId) return;
  const change = changes[requestKey(requestId)];
  if (change?.newValue) setStatus(change.newValue as RequestStatus);
});

async function restore(): Promise<void> {
  const saved = storeKey ? sessionStorage.getItem(storeKey) : null;
  if (!saved) {
    if (payload?.request_id) {
      requestId = payload.request_id;
      const key = requestKey(requestId);
      const stored = (await sessionArea()
        .get(key)
        .catch(() => ({}))) as Record<string, RequestStatus | undefined>;
      const status = stored[key] ?? "pending";
      if (status === "pending" && payload.request_expires_at && Date.parse(payload.request_expires_at) < Date.now()) {
        setStatus("expired");
      } else {
        if (payload.request_expires_at) armExpiry(payload.request_expires_at);
        setStatus(status);
      }
    }
    return;
  }
  try {
    const r = JSON.parse(saved) as { request_id: string; expires_at: string };
    requestId = r.request_id;
    const key = requestKey(r.request_id);
    const stored = (await sessionArea()
      .get(key)
      .catch(() => ({}))) as Record<string, RequestStatus | undefined>;
    const status = stored[key] ?? "pending";
    if (status === "pending" && Date.parse(r.expires_at) < Date.now()) setStatus("expired");
    else {
      armExpiry(r.expires_at);
      setStatus(status);
    }
  } catch {
    sessionStorage.removeItem(storeKey);
  }
}

function start(): void {
  render();
  void restore();
  if (payload?.mode === "challenge") main()?.querySelector<HTMLButtonElement>("button.primary")?.focus();
}

function main(): HTMLElement | null {
  return document.getElementById("app");
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
else start();
