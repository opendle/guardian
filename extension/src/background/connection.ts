// WebSocket client to the Mac app (docs/extension-protocol.md > Transport).
import { parseAppMessage, type AppToExt, type ExtToApp } from "../shared/protocol";
import type { Transport, TransportHooks } from "./transport";

export interface AppConfig {
  port: number;
  token: string;
  channel?: string;
}

export interface ConnectionHooks extends TransportHooks {
  loadConfig(): Promise<AppConfig | null>;
  hello(id: string, token: string): ExtToApp;
}

const HELLO_TIMEOUT_MS = 5000;
const HEARTBEAT_MS = 10_000;
const BACKOFF_MS = [500, 1000, 2000, 5000, 10_000];

type Waiter = { resolve: (m: AppToExt) => void; reject: (e: Error) => void; timer: ReturnType<typeof setTimeout> };

export class Connection implements Transport {
  private ws: WebSocket | null = null;
  private ready = false;
  private connecting = false;
  private attempt = 0;
  private retryTimer: ReturnType<typeof setTimeout> | undefined;
  private heartbeatTimer: ReturnType<typeof setInterval> | undefined;
  private waiters = new Map<string, Waiter>();
  private seq = 0;
  private readonly prefix = Math.random().toString(36).slice(2, 6);

  constructor(
    private hooks: ConnectionHooks,
    private heartbeat: () => ExtToApp,
  ) {}

  nextId(): string {
    return `${this.prefix}${++this.seq}`;
  }

  isReady(): boolean {
    return this.ready;
  }

  /** Opens the socket if it is not open or opening. Safe to call often (alarms). */
  async start(): Promise<void> {
    if (this.ws || this.connecting) return;
    this.connecting = true;
    clearTimeout(this.retryTimer);
    try {
      const config = await this.hooks.loadConfig();
      if (!config) throw new Error("no config");
      this.open(config);
    } catch {
      this.scheduleRetry();
    } finally {
      this.connecting = false;
    }
  }

  send(msg: ExtToApp): boolean {
    if (!this.ready || !this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(msg));
    return true;
  }

  /** Sends a message with `id` and resolves with the reply (`reply_to`). */
  request(msg: ExtToApp & { id: string }, timeoutMs = 10_000): Promise<AppToExt> {
    return new Promise((resolve, reject) => {
      if (!this.send(msg)) return reject(new Error("not connected"));
      const timer = setTimeout(() => {
        this.waiters.delete(msg.id);
        reject(new Error("timeout"));
      }, timeoutMs);
      this.waiters.set(msg.id, { resolve, reject, timer });
    });
  }

  private open(config: AppConfig): void {
    const ws = new WebSocket(`ws://127.0.0.1:${config.port}/ext/v1`);
    this.ws = ws;
    const helloId = this.nextId();
    const helloTimer = setTimeout(() => ws.close(), HELLO_TIMEOUT_MS);

    ws.onopen = () => ws.send(JSON.stringify(this.hooks.hello(helloId, config.token)));
    ws.onmessage = (ev) => {
      const msg = typeof ev.data === "string" ? parseAppMessage(ev.data) : null;
      if (!msg) return;
      if (!this.ready) {
        if (msg.type === "hello_ack" && msg.reply_to === helloId) {
          clearTimeout(helloTimer);
          this.ready = true;
          this.attempt = 0;
          this.heartbeatTimer = setInterval(() => this.send(this.heartbeat()), HEARTBEAT_MS);
          this.hooks.onReady(msg);
        }
        return;
      }
      if ("reply_to" in msg && msg.reply_to) {
        const w = this.waiters.get(msg.reply_to);
        if (w) {
          this.waiters.delete(msg.reply_to);
          clearTimeout(w.timer);
          if (msg.type === "error") w.reject(new Error(msg.code));
          else w.resolve(msg);
        }
      }
      this.hooks.onMessage(msg);
    };
    ws.onclose = () => {
      clearTimeout(helloTimer);
      clearInterval(this.heartbeatTimer);
      const wasReady = this.ready;
      this.ready = false;
      this.ws = null;
      for (const w of this.waiters.values()) {
        clearTimeout(w.timer);
        w.reject(new Error("closed"));
      }
      this.waiters.clear();
      if (wasReady) this.hooks.onClosed();
      this.scheduleRetry();
    };
  }

  private scheduleRetry(): void {
    clearTimeout(this.retryTimer);
    const delay = BACKOFF_MS[Math.min(this.attempt, BACKOFF_MS.length - 1)];
    this.attempt++;
    this.retryTimer = setTimeout(() => void this.start(), delay);
  }
}
