// E2E harness: a fake Mac app (WebSocket), a page server, and Chromium with the unpacked
// extension in a temporary profile. Nothing touches the developer's Chrome.
import { test as base, chromium, type BrowserContext, type Page, type Worker } from "@playwright/test";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { createServer as createHttpsServer } from "node:https";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { WebSocketServer, type WebSocket } from "ws";

export const EXTENSION_ID = "bmelmhjknkcpdfhhpjhdmdpbjmjogcag";
const ROOT = join(import.meta.dirname, "../..");
const FIXTURES = join(ROOT, "test/fixtures");

type Msg = Record<string, unknown> & { type: string };
type Verdict = "allow" | "block" | "challenge" | "pending" | "none";
interface Rule {
  verdict: Verdict;
  reason?: string;
  delayMs?: number;
  checkId?: string;
  requestId?: string;
  source?: string;
}

/** Fake Mac app. Decides by URL path: /block…, /challenge…, /slow… (pending), else allow. */
export class FakeApp {
  messages: Msg[] = [];
  origins: string[] = [];
  sockets = new Set<WebSocket>();
  private wss: WebSocketServer | null = null;
  private seq = 0;
  granted = new Set<string>();
  requestIds: string[] = [];
  /** Number of next access requests that fail (as when the server is not reachable). */
  failAccessRequests = 0;
  /** Like the server: the same client request_id gets the same request. */
  private requestsByClientId = new Map<string, string>();
  /** extension_version sent in hello_ack. */
  shipVersion = "1.0.0";
  /** Like the Mac app decision cache: the same URL gets the same check_id. */
  private checkIds = new Map<string, string>();
  override: ((url: string) => Rule | undefined) | null = null;

  constructor(
    public port: number,
    public token: string,
  ) {}

  async start(): Promise<void> {
    this.wss = new WebSocketServer({ host: "127.0.0.1", port: this.port, path: "/ext/v1" });
    await new Promise<void>((r) => this.wss!.once("listening", () => r()));
    this.wss.on("connection", (ws, req) => {
      this.origins.push(req.headers.origin ?? "");
      this.sockets.add(ws);
      ws.on("close", () => this.sockets.delete(ws));
      ws.on("message", (data) => this.onMessage(ws, JSON.parse(String(data)) as Msg));
    });
  }

  async stop(): Promise<void> {
    for (const s of this.sockets) s.terminate();
    await new Promise<void>((r) => (this.wss ? this.wss.close(() => r()) : r()));
    this.wss = null;
  }

  rule(url: string): Rule {
    const o = this.override?.(url);
    if (o) return o;
    if (this.granted.has(url)) return { verdict: "allow" };
    const path = new URL(url).pathname;
    if (path.startsWith("/block")) return { verdict: "block", reason: "Games are blocked until 18:00." };
    if (path.startsWith("/challenge"))
      return { verdict: "challenge", reason: "You watched a lot of videos today. Maybe take a break?" };
    if (path.startsWith("/slow")) return { verdict: "allow", delayMs: 1500 };
    return { verdict: "allow" };
  }

  push(msg: Msg): void {
    for (const s of this.sockets) s.send(JSON.stringify(msg));
  }

  of(type: string): Msg[] {
    return this.messages.filter((m) => m.type === type);
  }

  async waitFor(type: string, pred: (m: Msg) => boolean = () => true, timeout = 10_000): Promise<Msg> {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      const hit = this.messages.find((m) => m.type === type && pred(m));
      if (hit) return hit;
      await new Promise((r) => setTimeout(r, 50));
    }
    throw new Error(`no ${type} message; got: ${this.messages.map((m) => m.type).join(", ")}`);
  }

  private onMessage(ws: WebSocket, m: Msg): void {
    this.messages.push(m);
    const send = (x: Msg) => ws.send(JSON.stringify(x));
    switch (m.type) {
      case "hello":
        if (m.token !== this.token) return ws.close(4401);
        send({
          type: "hello_ack",
          reply_to: m.id,
          app_version: "1.0.0",
          extension_version: this.shipVersion,
          paired: true,
          timing: { pending_ui_delay_ms: 400 },
        });
        return;
      case "check": {
        const subject = m.subject as { url: string };
        const rule = this.rule(subject.url);
        if (rule.verdict === "none") return;
        const decision: Msg = {
          type: "decision",
          reply_to: m.id,
          tab_id: m.tab_id,
          subject_key: `web:${subject.url}`,
          decision: rule.verdict,
          source: rule.source ?? "rule",
          check_id: rule.checkId ?? this.checkIds.get(subject.url) ?? `check-${++this.seq}`,
        };
        this.checkIds.set(subject.url, decision.check_id as string);
        if (rule.reason) decision.reason = rule.reason;
        if (rule.requestId) {
          decision.request_id = rule.requestId;
          decision.request_expires_at = new Date(Date.now() + 3600_000).toISOString();
        }
        setTimeout(() => send(decision), rule.delayMs ?? 0);
        return;
      }
      case "challenge_response":
        send({ type: "ack", reply_to: m.id });
        return;
      case "access_request": {
        if (this.failAccessRequests > 0) {
          this.failAccessRequests--;
          send({ type: "error", reply_to: m.id, code: "server_unreachable", message: "Could not reach the server." });
          return;
        }
        const clientId = m.request_id as string;
        const requestId = this.requestsByClientId.get(clientId) ?? `req-${++this.seq}`;
        this.requestsByClientId.set(clientId, requestId);
        this.requestIds.push(requestId);
        send({
          type: "access_request_ack",
          reply_to: m.id,
          request_id: requestId,
          status: "pending",
          expires_at: new Date(Date.now() + 3600_000).toISOString(),
        });
        return;
      }
    }
  }
}

/** Serves fixture pages. Any host maps here (see --host-resolver-rules). */
function pageHandler(): (req: IncomingMessage, res: ServerResponse) => void {
  const tone = wavTone();
  return (req, res) => {
    const url = new URL(req.url ?? "/", "http://x");
    if (url.pathname === "/tone.wav") {
      res.writeHead(200, { "content-type": "audio/wav", "content-length": tone.length });
      return res.end(tone);
    }
    if (url.pathname === "/watch") {
      res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
      return res.end(readFileSync(join(FIXTURES, "youtube-watch.html")));
    }
    const name = decodeURIComponent(url.pathname.slice(1)) || "home";
    const title = url.searchParams.get("title") ?? `${name[0]?.toUpperCase()}${name.slice(1)} page`;
    const media = url.searchParams.has("media") ? `<audio id="a" src="/tone.wav" autoplay loop></audio>` : "";
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end(`<!doctype html><html lang="en"><head><title>${title}</title>
      <meta name="description" content="Description of ${name}.">
      <meta property="og:site_name" content="Test Site"></head>
      <body style="font:16px system-ui;margin:0;background:linear-gradient(135deg,#ffcf6f,#ff6f91 45%,#6f8bff);min-height:100vh">
      <div style="padding:48px;color:#fff"><h1 style="font-size:56px;margin:0 0 16px">${title}</h1>
      <p style="font-size:20px;max-width:560px">Lorem ipsum dolor sit amet, consectetur adipiscing elit. Integer posuere erat a ante venenatis dapibus.</p>
      <a id="next" href="/next">Next</a> <button id="spa" onclick="history.pushState({}, '', '/spa-' + Date.now())">SPA</button>
      </div>${media}</body></html>`);
  };
}

function listen(server: Server): Promise<number> {
  return new Promise((r) => server.listen(0, "127.0.0.1", () => r((server.address() as AddressInfo).port)));
}

/** Self-signed certificate for HSTS-preloaded hosts (www.youtube.com). Chromium runs with --ignore-certificate-errors. */
function selfSigned(dir: string): { key: Buffer; cert: Buffer } {
  const key = join(dir, "tls-key"),
    cert = join(dir, "tls-cert");
  execFileSync(
    "openssl",
    [
      "req",
      "-x509",
      "-newkey",
      "rsa:2048",
      "-nodes",
      "-days",
      "2",
      "-subj",
      "/CN=localhost",
      "-keyout",
      key,
      "-out",
      cert,
    ],
    { stdio: "ignore" },
  );
  return { key: readFileSync(key), cert: readFileSync(cert) };
}

function wavTone(seconds = 2, rate = 8000): Buffer {
  const n = seconds * rate;
  const b = Buffer.alloc(44 + n * 2);
  b.write("RIFF", 0);
  b.writeUInt32LE(36 + n * 2, 4);
  b.write("WAVEfmt ", 8);
  b.writeUInt32LE(16, 16);
  b.writeUInt16LE(1, 20);
  b.writeUInt16LE(1, 22);
  b.writeUInt32LE(rate, 24);
  b.writeUInt32LE(rate * 2, 28);
  b.writeUInt16LE(2, 32);
  b.writeUInt16LE(16, 34);
  b.write("data", 36);
  b.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i++) b.writeInt16LE(Math.round(Math.sin((i * 2 * Math.PI * 440) / rate) * 3000), 44 + i * 2);
  return b;
}

async function freePort(): Promise<number> {
  const s = createServer();
  await new Promise<void>((r) => s.listen(0, "127.0.0.1", () => r()));
  const port = (s.address() as AddressInfo).port;
  await new Promise((r) => s.close(r));
  return port;
}

export interface Fixtures {
  /** Path of a page to open in a Chrome app window at launch (as an installed web app), on host pwa.test. */
  appWindowPath: string;
  app: FakeApp;
  context: BrowserContext;
  sw: Worker;
  origin: (host: string) => string;
  extUrl: (path: string) => string;
}

export const test = base.extend<Fixtures>({
  appWindowPath: ["", { option: true }],
  // eslint-disable-next-line no-empty-pattern
  app: async ({}, use) => {
    const app = new FakeApp(await freePort(), "test-token-" + Math.random().toString(36).slice(2));
    await app.start();
    await use(app);
    await app.stop();
  },
  context: async ({ app, appWindowPath }, use) => {
    const tmp = mkdtempSync(join(tmpdir(), "pc-ext-e2e-"));
    const ext = join(tmp, "extension");
    cpSync(join(ROOT, "dist"), ext, { recursive: true });
    writeFileSync(join(ext, "config.json"), JSON.stringify({ port: app.port, token: app.token, channel: "dev" }));
    const handler = pageHandler();
    const server = createServer(handler);
    const tls = createHttpsServer(selfSigned(tmp), handler);
    const port = await listen(server);
    const tlsPort = await listen(tls as unknown as Server);
    await enableDeveloperMode(join(tmp, "profile"));
    const context = await chromium.launchPersistentContext(join(tmp, "profile"), {
      channel: "chromium",
      headless: true,
      viewport: { width: 1100, height: 720 },
      args: [
        `--disable-extensions-except=${ext}`,
        `--load-extension=${ext}`,
        `--host-resolver-rules=MAP www.youtube.com 127.0.0.1:${tlsPort}, MAP * 127.0.0.1:${port}, EXCLUDE 127.0.0.1`,
        "--ignore-certificate-errors",
        "--autoplay-policy=no-user-gesture-required",
        ...(appWindowPath ? [`--app=http://pwa.test${appWindowPath}`] : []),
      ],
    });
    await use(context);
    await context.close();
    server.close();
    tls.close();
    rmSync(tmp, { recursive: true, force: true });
  },
  sw: async ({ context }, use) => {
    const sw = context.serviceWorkers()[0] ?? (await context.waitForEvent("serviceworker"));
    await use(sw);
  },
  // eslint-disable-next-line no-empty-pattern
  origin: async ({}, use) => {
    await use((host) => `http://${host}`);
  },
  // eslint-disable-next-line no-empty-pattern
  extUrl: async ({}, use) => {
    await use((path) => `chrome-extension://${EXTENSION_ID}/${path}`);
  },
});

export const expect = test.expect;

/**
 * As on a kid Mac (unpacked extension). Without it, chrome.runtime.reload() disables the extension.
 * Set in a first run without the extension: toggling it later reloads the extension.
 */
async function enableDeveloperMode(profile: string): Promise<void> {
  const context = await chromium.launchPersistentContext(profile, { channel: "chromium", headless: true });
  const page = context.pages()[0] ?? (await context.newPage());
  await page.goto("chrome://extensions");
  await page.locator("#devMode").click();
  await expect.poll(() => page.locator("#devMode").evaluate((e) => (e as HTMLInputElement).checked)).toBe(true);
  await context.close();
}

/** True when the in-page guard host is attached. */
export function hasGuard(page: Page): Promise<boolean> {
  return page.evaluate(() => !!document.querySelector("pc-guard"));
}

export async function waitGuard(page: Page, present: boolean, timeout = 10_000): Promise<void> {
  await expect.poll(() => hasGuard(page), { timeout }).toBe(present);
}

export async function restriction(page: Page) {
  const pattern = /^chrome-extension:\/\/[a-p]{32}\/blocked\.html#/;
  await expect
    .poll(async () =>
      page
        .frame({ url: pattern })
        ?.getByRole("heading")
        .isVisible()
        .catch(() => false),
    )
    .toBe(true);
  const frame = page.frame({ url: pattern })!;
  await expect(frame.getByRole("heading")).toBeVisible();
  return frame;
}
