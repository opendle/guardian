// The overlay and the fallback page use the same request controls.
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
  padding: clamp(24px, 15vh, 180px) 20px 32px;
  grid-template-columns: minmax(0, 1fr);
}
.column {
  width: min(420px, 100%);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 18px;
  text-align: center;
  --orb-size: 84px;
  --h1-size: clamp(25px, 7vw, 32px);
  animation: pc-rise 420ms cubic-bezier(0.2, 0.9, 0.25, 1.05) both;
}
.column h1 { margin-top: 10px; }
.stack { display: grid; gap: 12px; justify-items: center; width: 100%; }
.reason { font-size: 17px; overflow-wrap: anywhere; }
.stack, .panel { min-width: 0; grid-template-columns: minmax(0, 1fr); }
button.quiet { color: var(--accent); background: transparent; justify-self: center; }
button.quiet:hover { background:var(--quiet); }
@media (max-height: 640px) {
  main { padding-top: 24px; }
  .column { --orb-size: 56px; gap: 12px; }
}
@media (max-width: 360px) {
  button { padding: 0 8px; }
}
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
  font: 16px/1.45 var(--body);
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
const embedded = window !== window.top;
const storeKey = payload ? `pc-request:${payload.subject_key}` : "";
/** Request ID of a send with no answer yet: a retry reuses it, so the parent gets one request. */
const attemptKey = payload ? `pc-attempt:${payload.subject_key}` : "";
let view: View = { kind: "idle" };
let requestId: string | null = null;
let expiryTimer: ReturnType<typeof setTimeout> | undefined;
let draft = "";
let attempt: string | null = null;

// Safari can deny access to sessionStorage in a third-party frame.
function read(key: string): string | null {
  try {
    return sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

function save(key: string, value: string | null): void {
  try {
    if (value === null) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, value);
  } catch {
    // The current frame keeps the request ID for retries.
  }
}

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
      if (payload?.mode === "challenge")
        return `<div class="panel">
        <p class="note">Your parents can see if you continue.</p>
        <div class="actions"><button class="secondary" data-act="continue">Continue</button>${back("primary")}</div>
        <button class="quiet" data-act="ask">Ask a parent</button>
      </div>`;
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
  document.documentElement.dataset.mode = challenge ? "challenge" : "block";
  const title = payload ? displayTitle(payload.subject) : "";
  const host = payload ? displayHost(payload.url) : "";
  document.title = host || "Blocked";

  const subject = payload
    ? `<div class="subject">${title ? `<div class="title">${esc(title)}</div>` : ""}<div class="host">${esc(host)}</div></div>`
    : "";
  const reason = payload
    ? `<p class="reason">${esc(payload.reason || "Your family rules limit access to this page.")}</p>`
    : "";

  main.innerHTML = `<div class="column">
      <div class="orb">${challenge ? ICONS.question : ICONS.pause}</div>
      <h1>${challenge ? "Do you want to continue?" : "This page is blocked"}</h1>
      <div class="stack">${subject}${reason}</div>
      ${actionsHtml()}
    </div>`;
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
      if (payload && embedded) {
        await send({ type: "block_choice", payload, choice: "go_back" });
        return;
      }
      if (payload?.mode === "challenge") void send({ type: "block_choice", payload, choice: "go_back" });
      await goBack();
      break;
    case "continue":
      if (!payload) return;
      await send({ type: "block_choice", payload, choice: "continue" });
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
  attempt ??= read(attemptKey) ?? crypto.randomUUID();
  save(attemptKey, attempt);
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
  save(attemptKey, null);
  attempt = null;
  requestId = res.request_id;
  save(
    storeKey,
    JSON.stringify({ request_id: res.request_id, expires_at: res.expires_at, check_id: payload.check_id }),
  );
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
    save(storeKey, null);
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
  if (!payload) return;
  let id = payload.request_id;
  let expiresAt = payload.request_expires_at;
  let checkId = payload.check_id;
  if (!id) {
    const saved = read(storeKey);
    if (!saved) return;
    try {
      const r = JSON.parse(saved) as { request_id: string; expires_at: string; check_id?: string };
      id = r.request_id;
      expiresAt = r.expires_at;
      checkId = r.check_id;
    } catch {
      save(storeKey, null);
      return;
    }
  }
  requestId = id;
  const key = requestKey(id);
  const stored = (await sessionArea()
    .get(key)
    .catch(() => ({}))) as Record<string, RequestStatus | undefined>;
  if (view.kind !== "idle") return;
  const status = stored[key] ?? "pending";
  const expired = !!expiresAt && Date.parse(expiresAt) <= Date.now();
  if (status === "approved" || (checkId !== payload.check_id && (expired || status !== "pending"))) {
    save(storeKey, null);
    requestId = null;
    return;
  }
  if (expiresAt) armExpiry(expiresAt);
  setStatus(expired && status === "pending" ? "expired" : status);
}

function start(): void {
  render();
  void restore();
  if (payload && embedded) void send({ type: "guard_ready", subject_key: payload.subject_key });
  const focusBack = () =>
    document.querySelector<HTMLButtonElement>("button[data-act=back]")?.focus({ preventScroll: true });
  if (embedded) window.addEventListener("focus", focusBack, { once: true });
  focusBack();
}

if (!embedded) window.addEventListener("hashchange", () => location.reload());

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
else start();
