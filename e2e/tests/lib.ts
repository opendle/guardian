// Stack helpers: the server container, the dev Mac app, kid browsers, test pages, a local push service.
import { chromium, expect, type BrowserContext, type Page } from "@playwright/test"
import { execFileSync, spawn, type ChildProcess } from "node:child_process"
import { createDecipheriv, createECDH, createHmac, randomBytes } from "node:crypto"
import { appendFileSync, mkdirSync, mkdtempSync } from "node:fs"
import { createServer, type IncomingMessage, type Server } from "node:http"
import type { AddressInfo } from "node:net"
import { homedir } from "node:os"
import { join } from "node:path"

function env(name: string): string {
  const v = process.env[name]
  if (!v) throw new Error(`${name} is not set: run the stack with e2e/run.sh`)
  return v
}

export const E = {
  base: env("E2E_BASE"),
  container: env("E2E_CONTAINER"),
  app: env("E2E_MAC_APP"),
  ax: env("E2E_AX"),
  tmp: env("E2E_TMP"),
  /** Real LLM calls (key in the container env). */
  llm: process.env.E2E_LLM === "1",
}

export const DEV_ID = "io.github.tubededentifrice.ParentalControl.dev"
export const CFT_ID = "com.google.chrome.for.testing"
export const EXTENSION_DIR = join(homedir(), "Library/Application Support", DEV_ID, "ChromeExtension")

export function admin(...args: string[]): string {
  return execFileSync("docker", ["exec", E.container, "pc-admin", ...args], { encoding: "utf8" })
}

export interface CheckRow {
  decision: string
  source: string
  reason: string | null
  parent_note: string | null
  llm_pending: boolean
}

/** Newest decision log row for a subject key (read-only query in the container). */
export function lastCheck(subjectKey: string): CheckRow | null {
  const py = `import json,sqlite3,sys
c=sqlite3.connect("file:/data/app.db?mode=ro",uri=True)
r=c.execute('select k.decision,k.source,k.reason,k.parent_note,k.llm_pending from "check" k join subject s on s.id=k.subject_id where s.key=? order by k.created_at desc limit 1',(sys.argv[1],)).fetchone()
print(json.dumps(r and dict(zip(["decision","source","reason","parent_note","llm_pending"],r))))`
  const out = execFileSync("docker", ["exec", E.container, "python", "-c", py, subjectKey], { encoding: "utf8" })
  return JSON.parse(out) as CheckRow | null
}

export async function virtualAuthenticator(page: Page): Promise<void> {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send("WebAuthn.enable")
  await cdp.send("WebAuthn.addVirtualAuthenticator", {
    options: {
      protocol: "ctap2",
      transport: "internal",
      hasResidentKey: true,
      hasUserVerification: true,
      isUserVerified: true,
      automaticPresenceSimulation: true,
    },
  })
}

export async function shot(page: Page, name: string): Promise<void> {
  mkdirSync("test-results/shots", { recursive: true })
  await page.screenshot({ path: `test-results/shots/${name}.png` })
}

/** The dev build, run in the foreground like `make -C macos dev`. */
export class MacApp {
  proc: ChildProcess | null = null
  lines: string[] = []

  start(): void {
    this.proc = spawn(E.app, [], {
      // Headless Chrome for Testing counts as frontmost: on-screen time does not need the developer's focus.
      env: { ...process.env, PC_DEV_ENFORCE: "com.apple.TextEdit", PC_DEV_FRONTMOST: CFT_ID },
      stdio: ["ignore", "pipe", "pipe"],
    })
    const onData = (b: Buffer) => {
      const text = b.toString()
      appendFileSync(join(E.tmp, "mac.log"), text)
      this.lines.push(...text.split("\n").filter(Boolean))
    }
    this.proc.stdout!.on("data", onData)
    this.proc.stderr!.on("data", onData)
  }

  get pid(): number {
    return this.proc?.pid ?? 0
  }

  mark(): number {
    return this.lines.length
  }

  async waitLog(re: RegExp, from = 0, timeout = 20_000): Promise<string> {
    let hit = ""
    await expect
      .poll(() => (hit = this.lines.slice(from).find((l) => re.test(l)) ?? ""), { timeout, message: `mac log ${re}` })
      .not.toBe("")
    return hit
  }

  async stop(signal: NodeJS.Signals): Promise<void> {
    const p = this.proc
    if (!p || p.exitCode !== null || p.signalCode !== null) return
    const exited = new Promise((r) => p.once("exit", r))
    p.kill(signal)
    await exited
    this.proc = null
  }

  ax(...args: string[]): string {
    return execFileSync(E.ax, args, { encoding: "utf8" })
  }
}

/** Test pages for any `*.test` host (Chromium maps them here). */
export class PageServer {
  constructor(
    private server: Server,
    public port: number,
  ) {}

  static async start(): Promise<PageServer> {
    const tone = wav()
    const server = createServer((req, res) => {
      const url = new URL(req.url ?? "/", `http://${req.headers.host}`)
      if (url.pathname === "/tone.wav") {
        res.writeHead(200, { "content-type": "audio/wav", "content-length": tone.length })
        return res.end(tone)
      }
      const title = url.searchParams.get("title") ?? `${url.hostname}${url.pathname}`
      // Playing media keeps the page on screen when the Mac has no input (idle rule).
      const media = url.searchParams.has("media") ? `<audio src="/tone.wav" autoplay loop></audio>` : ""
      res.writeHead(200, { "content-type": "text/html; charset=utf-8" })
      res.end(`<!doctype html><html lang="en"><head><title>${title}</title>
        <meta name="description" content="E2E page ${title}."></head>
        <body style="font:20px system-ui;padding:48px"><h1>${title}</h1>${media}</body></html>`)
    })
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r))
    return new PageServer(server, (server.address() as AddressInfo).port)
  }

  close(): void {
    this.server.close()
  }
}

function wav(seconds = 2, rate = 8000): Buffer {
  const n = seconds * rate
  const b = Buffer.alloc(44 + n * 2)
  b.write("RIFF", 0)
  b.writeUInt32LE(36 + n * 2, 4)
  b.write("WAVEfmt ", 8)
  b.writeUInt32LE(16, 16)
  b.writeUInt16LE(1, 20)
  b.writeUInt16LE(1, 22)
  b.writeUInt32LE(rate, 24)
  b.writeUInt32LE(rate * 2, 28)
  b.writeUInt16LE(2, 32)
  b.writeUInt16LE(16, 34)
  b.write("data", 36)
  b.writeUInt32LE(n * 2, 40)
  for (let i = 0; i < n; i++) b.writeInt16LE(Math.round(Math.sin((i * 2 * Math.PI * 440) / rate) * 3000), 44 + i * 2)
  return b
}

/** Kid Chrome: a temp profile with the extension folder that the dev Mac app installed. */
export async function kidBrowser(opts: { pagePort: number; extension: boolean; headless: boolean }) {
  const profile = mkdtempSync(join(E.tmp, "profile-"))
  const args = [
    `--host-resolver-rules=MAP *.test 127.0.0.1:${opts.pagePort}`,
    "--mute-audio",
    "--autoplay-policy=no-user-gesture-required",
  ]
  if (opts.extension) args.push(`--disable-extensions-except=${EXTENSION_DIR}`, `--load-extension=${EXTENSION_DIR}`)
  const context = await chromium.launchPersistentContext(profile, {
    channel: "chromium",
    headless: opts.headless,
    viewport: { width: 1100, height: 720 },
    args,
  })
  return context
}

/** True when the extension in-page guard (pending, challenge, offline) is attached. */
export function hasGuard(page: Page): Promise<boolean> {
  return page.evaluate(() => !!document.querySelector("pc-guard"))
}

export interface PushMessage {
  type: string
  title: string
  body: string
  url: string
  tag: string
  kid_id?: string
  request_id?: string
  device_id?: string
  actions?: { action: string; title: string }[]
}

/**
 * A local Web Push service. The server encrypts each push (RFC 8291, aes128gcm) for our key;
 * we decrypt it, so the test sees the exact payload the PWA service worker gets.
 */
export class PushReceiver {
  messages: PushMessage[] = []
  private ecdh = createECDH("prime256v1")
  private auth = randomBytes(16)

  private constructor(
    private server: Server,
    public port: number,
  ) {
    this.ecdh.generateKeys()
  }

  static async start(): Promise<PushReceiver> {
    const server = createServer()
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r))
    const p = new PushReceiver(server, (server.address() as AddressInfo).port)
    server.on("request", (req, res) => p.onRequest(req, res.writeHead(201).end.bind(res)))
    return p
  }

  /** Body for POST /api/push/subscriptions. The container reaches the host as host.docker.internal. */
  subscription() {
    const b64 = (b: Buffer) => b.toString("base64url")
    return {
      endpoint: `http://host.docker.internal:${this.port}/push/e2e`,
      keys: { p256dh: b64(this.ecdh.getPublicKey()), auth: b64(this.auth) },
    }
  }

  async waitFor(pred: (m: PushMessage) => boolean, timeout = 20_000): Promise<PushMessage> {
    let hit: PushMessage | undefined
    await expect
      .poll(() => (hit = this.messages.find(pred)), { timeout, message: "push message" })
      .toBeTruthy()
    return hit!
  }

  close(): void {
    this.server.close()
  }

  private onRequest(req: IncomingMessage, done: () => void): void {
    const chunks: Buffer[] = []
    req.on("data", (c: Buffer) => chunks.push(c))
    req.on("end", () => {
      try {
        this.messages.push(JSON.parse(this.decrypt(Buffer.concat(chunks))) as PushMessage)
      } catch (e) {
        console.error("push decrypt failed", e)
      }
      done()
    })
  }

  private decrypt(body: Buffer): string {
    const hmac = (key: Buffer, data: Buffer) => createHmac("sha256", key).update(data).digest()
    const salt = body.subarray(0, 16)
    const idlen = body[20]!
    const serverKey = body.subarray(21, 21 + idlen)
    const data = body.subarray(21 + idlen)
    const prkKey = hmac(this.auth, this.ecdh.computeSecret(serverKey))
    const info = Buffer.concat([Buffer.from("WebPush: info\0"), this.ecdh.getPublicKey(), serverKey, Buffer.from([1])])
    const prk = hmac(salt, hmac(prkKey, info))
    const cek = hmac(prk, Buffer.from("Content-Encoding: aes128gcm\0\x01")).subarray(0, 16)
    const nonce = hmac(prk, Buffer.from("Content-Encoding: nonce\0\x01")).subarray(0, 12)
    const d = createDecipheriv("aes-128-gcm", cek, nonce)
    d.setAuthTag(data.subarray(data.length - 16))
    const plain = Buffer.concat([d.update(data.subarray(0, data.length - 16)), d.final()])
    let end = plain.length - 1
    while (end > 0 && plain[end] === 0) end--
    return plain.subarray(0, end).toString() // drop the 0x02 padding delimiter
  }
}

/** Minimal device API client for a second, simulated kid Mac. */
export class FakeDevice {
  constructor(
    private token: string,
    public id: string,
  ) {}

  static async pair(code: string): Promise<FakeDevice> {
    const r = await fetch(`${E.base}/api/device/v1/pair`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ code, platform: "macos", os_version: "26.1", client_version: "1.0.0" }),
    })
    expect(r.status).toBe(200)
    const j = (await r.json()) as { device_token: string; device_id: string }
    return new FakeDevice(j.device_token, j.device_id)
  }

  async post(path: string, body: unknown): Promise<number> {
    const r = await fetch(`${E.base}/api/device/v1${path}`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${this.token}` },
      body: JSON.stringify(body),
    })
    return r.status
  }
}
