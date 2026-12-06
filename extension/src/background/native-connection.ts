// Safari native-messaging transport: request/reply + long-poll push loop to the iPadOS app extension handler.
import { asAppMessage, type AppToExt, type ExtToApp } from "../shared/protocol";
import type { Transport, TransportHooks } from "./transport";

export const NATIVE_APP_ID = "io.github.tubededentifrice.ParentalControl";
export const POLL_TIMEOUT_MS = 20_000;
const HEARTBEAT_MS = 10_000;
const BACKOFF_MS = [500, 1000, 2000, 5000, 10_000] as const;

export interface NativeTimers {
  setTimeout(fn: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
  setInterval(fn: () => void, ms: number): unknown;
  clearInterval(handle: unknown): void;
}

export interface NativeBridgeHooks extends TransportHooks {
  sendNative(msg: unknown): Promise<unknown>;
  hello(id: string): ExtToApp;
}

export interface NativeBridgeOptions {
  timers?: NativeTimers;
  pollTimeoutMs?: number;
  heartbeatMs?: number;
  backoffMs?: readonly number[];
}

interface NativeEnvelope {
  reply: AppToExt | null;
  events: AppToExt[];
}

type Waiter = {
  resolve: (m: AppToExt) => void;
  reject: (e: Error) => void;
  timer: unknown;
};

const DEFAULT_TIMERS: NativeTimers = {
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
  setInterval: (fn, ms) => setInterval(fn, ms),
  clearInterval: (h) => clearInterval(h as ReturnType<typeof setInterval>),
};

function parseEnvelope(raw: unknown): NativeEnvelope {
  if (!raw || typeof raw !== "object") return { reply: null, events: [] };
  const obj = raw as { reply?: unknown; events?: unknown };
  const reply = asAppMessage(obj.reply);
  const events: AppToExt[] = [];
  if (Array.isArray(obj.events)) {
    for (const item of obj.events) {
      const msg = asAppMessage(item);
      if (msg) events.push(msg);
    }
  }
  return { reply, events };
}

export class NativeBridgeConnection implements Transport {
  private readonly timers: NativeTimers;
  private readonly pollTimeoutMs: number;
  private readonly heartbeatMs: number;
  private readonly backoffMs: readonly number[];
  private ready = false;
  private connecting = false;
  private stopped = false;
  private generation = 0;
  private attempt = 0;
  private pollInFlight = false;
  private retryTimer: unknown;
  private heartbeatTimer: unknown;
  private waiters = new Map<string, Waiter>();
  private seq = 0;
  private readonly prefix = Math.random().toString(36).slice(2, 6);

  constructor(
    private readonly hooks: NativeBridgeHooks,
    private readonly heartbeat: () => ExtToApp,
    options: NativeBridgeOptions = {},
  ) {
    this.timers = options.timers ?? DEFAULT_TIMERS;
    this.pollTimeoutMs = options.pollTimeoutMs ?? POLL_TIMEOUT_MS;
    this.heartbeatMs = options.heartbeatMs ?? HEARTBEAT_MS;
    this.backoffMs = options.backoffMs ?? BACKOFF_MS;
  }

  nextId(): string {
    return `${this.prefix}${++this.seq}`;
  }

  isReady(): boolean {
    return this.ready;
  }

  /** Connects via native `hello` if not ready or connecting. Safe to call on alarms. */
  async start(): Promise<void> {
    this.stopped = false;
    if (this.ready || this.connecting) return;
    this.connecting = true;
    this.timers.clearTimeout(this.retryTimer);
    this.retryTimer = undefined;
    const gen = ++this.generation;
    const helloId = this.nextId();
    try {
      const raw = await this.hooks.sendNative(this.hooks.hello(helloId));
      if (this.stopped || gen !== this.generation) {
        this.connecting = false;
        return;
      }
      const env = parseEnvelope(raw);
      if (env.reply?.type !== "hello_ack" || env.reply.reply_to !== helloId) {
        throw new Error("invalid hello_ack");
      }
      this.connecting = false;
      this.ready = true;
      this.attempt = 0;
      this.heartbeatTimer = this.timers.setInterval(() => {
        this.send(this.heartbeat());
      }, this.heartbeatMs);
      this.hooks.onReady(env.reply);
      if (this.stopped || !this.ready || gen !== this.generation) return;
      for (const ev of env.events) this.handleMessage(ev);
      this.ensurePolling(gen);
    } catch {
      this.connecting = false;
      if (this.stopped || gen !== this.generation) return;
      this.scheduleRetry();
    }
  }

  send(msg: ExtToApp): boolean {
    if (!this.ready || this.stopped) return false;
    const gen = this.generation;
    void this.dispatchSend(msg, gen);
    return true;
  }

  /** Sends a message with `id` and resolves with the correlated reply (`reply_to`). */
  request(msg: ExtToApp & { id: string }, timeoutMs = 10_000): Promise<AppToExt> {
    return new Promise((resolve, reject) => {
      if (!this.ready || this.stopped) return reject(new Error("not connected"));
      const gen = this.generation;
      const timer = this.timers.setTimeout(() => {
        this.waiters.delete(msg.id);
        reject(new Error("timeout"));
      }, timeoutMs);
      this.waiters.set(msg.id, { resolve, reject, timer });
      void this.hooks.sendNative(msg).then(
        (raw) => {
          if (this.stopped || gen !== this.generation) return;
          this.handleEnvelope(parseEnvelope(raw), msg.id);
        },
        () => {
          if (this.stopped || gen !== this.generation) return;
          const w = this.waiters.get(msg.id);
          if (w) {
            this.waiters.delete(msg.id);
            this.timers.clearTimeout(w.timer);
            w.reject(new Error("native bridge error"));
          }
          this.handleFailure(gen);
        },
      );
    });
  }

  /** Stops timers, polling, and pending requests without scheduling a retry. */
  stop(): void {
    this.stopped = true;
    this.generation++;
    this.connecting = false;
    this.ready = false;
    this.pollInFlight = false;
    this.timers.clearTimeout(this.retryTimer);
    this.retryTimer = undefined;
    this.timers.clearInterval(this.heartbeatTimer);
    this.heartbeatTimer = undefined;
    this.rejectWaiters("stopped");
  }

  private async dispatchSend(msg: ExtToApp, gen: number): Promise<void> {
    try {
      const raw = await this.hooks.sendNative(msg);
      if (this.stopped || gen !== this.generation) return;
      this.handleEnvelope(parseEnvelope(raw));
    } catch {
      if (this.stopped || gen !== this.generation) return;
      this.handleFailure(gen);
    }
  }

  private ensurePolling(gen: number): void {
    if (this.stopped || !this.ready || gen !== this.generation || this.pollInFlight) return;
    this.pollInFlight = true;
    void this.runPoll(gen);
  }

  private async runPoll(gen: number): Promise<void> {
    while (!this.stopped && this.ready && gen === this.generation) {
      try {
        const raw = await this.hooks.sendNative({ type: "poll", timeout_ms: this.pollTimeoutMs });
        if (this.stopped || !this.ready || gen !== this.generation) break;
        this.handleEnvelope(parseEnvelope(raw));
      } catch {
        if (this.stopped || gen !== this.generation) break;
        this.pollInFlight = false;
        this.handleFailure(gen);
        return;
      }
    }
    if (gen === this.generation) this.pollInFlight = false;
  }

  private handleEnvelope(env: NativeEnvelope, requestId?: string): void {
    if (env.reply) this.handleMessage(env.reply, requestId);
    for (const ev of env.events) this.handleMessage(ev);
  }

  private handleMessage(msg: AppToExt, fallbackRequestId?: string): void {
    const replyTo = "reply_to" in msg && msg.reply_to ? msg.reply_to : fallbackRequestId;
    if (replyTo) {
      const w = this.waiters.get(replyTo);
      if (w) {
        this.waiters.delete(replyTo);
        this.timers.clearTimeout(w.timer);
        if (msg.type === "error") w.reject(new Error(msg.code));
        else w.resolve(msg);
      }
    }
    this.hooks.onMessage(msg);
  }

  private handleFailure(gen: number): void {
    if (this.stopped || gen !== this.generation) return;
    const wasReady = this.ready;
    this.generation++;
    this.ready = false;
    this.pollInFlight = false;
    this.timers.clearInterval(this.heartbeatTimer);
    this.heartbeatTimer = undefined;
    this.rejectWaiters("closed");
    if (wasReady) this.hooks.onClosed();
    this.scheduleRetry();
  }

  private rejectWaiters(reason: string): void {
    for (const w of this.waiters.values()) {
      this.timers.clearTimeout(w.timer);
      w.reject(new Error(reason));
    }
    this.waiters.clear();
  }

  private scheduleRetry(): void {
    if (this.stopped) return;
    this.timers.clearTimeout(this.retryTimer);
    const delay = this.backoffMs[Math.min(this.attempt, this.backoffMs.length - 1)] ?? 10_000;
    this.attempt++;
    this.retryTimer = this.timers.setTimeout(() => {
      this.retryTimer = undefined;
      void this.start();
    }, delay);
  }
}
