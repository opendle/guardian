import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  NATIVE_APP_ID,
  NativeBridgeConnection,
  POLL_TIMEOUT_MS,
  type NativeTimers,
} from "../../src/background/native-connection";
import { parseSafariVersion } from "../../src/shared/browser";
import type { AppToExt, ExtToApp, HelloAck } from "../../src/shared/protocol";

type Deferred<T> = {
  promise: Promise<T>;
  resolve: (v: T) => void;
  reject: (e: unknown) => void;
};

function deferred<T>(): Deferred<T> {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function flushMicrotasks(): Promise<void> {
  for (let i = 0; i < 6; i++) await Promise.resolve();
}

function makeAck(replyTo: string, paired = true): HelloAck {
  return {
    type: "hello_ack",
    reply_to: replyTo,
    app_version: "1.0.0",
    extension_version: "1.0.0",
    paired,
    timing: { pending_ui_delay_ms: 400 },
  };
}

class FakeNativeBridge {
  calls: { msg: unknown; deferred: Deferred<unknown> }[] = [];
  readyAcks: HelloAck[] = [];
  closedCount = 0;
  messages: AppToExt[] = [];
  windowFocused = true;
  conn: NativeBridgeConnection;

  constructor(timers?: NativeTimers) {
    this.conn = new NativeBridgeConnection(
      {
        sendNative: (msg) => {
          const d = deferred<unknown>();
          this.calls.push({ msg, deferred: d });
          return d.promise;
        },
        hello: (id) => ({
          type: "hello",
          id,
          token: "",
          protocol: 1,
          extension_version: "1.0.0",
          instance_id: "inst-1",
          chrome_version: "17.5",
        }),
        onReady: (ack) => this.readyAcks.push(ack),
        onClosed: () => this.closedCount++,
        onMessage: (msg) => this.messages.push(msg),
      },
      () => ({ type: "heartbeat", window_focused: this.windowFocused }),
      { timers },
    );
  }

  ofType(type: string) {
    return this.calls.filter((c) => (c.msg as { type?: string }).type === type);
  }

  lastOfType(type: string) {
    return this.ofType(type).at(-1);
  }
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("NativeBridgeConnection", () => {
  it("exports the expected native app ID and long-poll timeout", () => {
    expect(NATIVE_APP_ID).toBe("io.github.tubededentifrice.ParentalControl");
    expect(POLL_TIMEOUT_MS).toBe(20_000);
  });

  it("completes hello/hello_ack handshake, dispatches bundled events, and starts a single poll loop", async () => {
    const fake = new FakeNativeBridge();
    const startPromise = fake.conn.start();
    expect(fake.conn.isReady()).toBe(false);

    // Second start() while connecting is a no-op.
    await fake.conn.start();
    expect(fake.ofType("hello")).toHaveLength(1);

    const helloCall = fake.lastOfType("hello")!;
    const helloMsg = helloCall.msg as Extract<ExtToApp, { type: "hello" }>;
    expect(helloMsg).toMatchObject({
      type: "hello",
      token: "",
      protocol: 1,
      extension_version: "1.0.0",
      instance_id: "inst-1",
      chrome_version: "17.5",
    });

    const bundledRecheck: AppToExt = { type: "recheck", all: true };
    helloCall.deferred.resolve({ reply: makeAck(helloMsg.id, true), events: [bundledRecheck] });
    await startPromise;
    await flushMicrotasks();

    expect(fake.conn.isReady()).toBe(true);
    expect(fake.readyAcks).toHaveLength(1);
    expect(fake.readyAcks[0]?.paired).toBe(true);
    expect(fake.messages).toEqual([bundledRecheck]);

    // Starts exactly one concurrent poll.
    expect(fake.ofType("poll")).toHaveLength(1);
    expect(fake.lastOfType("poll")!.msg).toEqual({ type: "poll", timeout_ms: POLL_TIMEOUT_MS });

    // Calling start() again while ready does not send another hello or duplicate poll.
    await fake.conn.start();
    expect(fake.ofType("hello")).toHaveLength(1);
    expect(fake.ofType("poll")).toHaveLength(1);

    fake.conn.stop();
  });

  it("propagates paired: false in hello_ack without closing", async () => {
    const fake = new FakeNativeBridge();
    const p = fake.conn.start();
    const helloCall = fake.lastOfType("hello")!;
    const helloId = (helloCall.msg as { id: string }).id;
    helloCall.deferred.resolve({ reply: makeAck(helloId, false), events: [] });
    await p;

    expect(fake.conn.isReady()).toBe(true);
    expect(fake.readyAcks[0]?.paired).toBe(false);
    expect(fake.closedCount).toBe(0);

    fake.conn.stop();
  });

  it("sends heartbeats every 10 s while connected", async () => {
    const fake = new FakeNativeBridge();
    const p = fake.conn.start();
    const helloCall = fake.lastOfType("hello")!;
    helloCall.deferred.resolve({ reply: makeAck((helloCall.msg as { id: string }).id) });
    await p;

    expect(fake.ofType("heartbeat")).toHaveLength(0);
    vi.advanceTimersByTime(10_000);
    expect(fake.ofType("heartbeat")).toHaveLength(1);
    expect(fake.lastOfType("heartbeat")!.msg).toEqual({ type: "heartbeat", window_focused: true });
    fake.lastOfType("heartbeat")!.deferred.resolve({ reply: null, events: [] });

    fake.windowFocused = false;
    vi.advanceTimersByTime(10_000);
    expect(fake.ofType("heartbeat")).toHaveLength(2);
    expect(fake.lastOfType("heartbeat")!.msg).toEqual({ type: "heartbeat", window_focused: false });

    fake.conn.stop();
    vi.advanceTimersByTime(30_000);
    expect(fake.ofType("heartbeat")).toHaveLength(2);
  });

  it("delivers inline replies and events from send() and unsolicited pushes from poll()", async () => {
    const fake = new FakeNativeBridge();
    const p = fake.conn.start();
    const helloCall = fake.lastOfType("hello")!;
    helloCall.deferred.resolve({ reply: makeAck((helloCall.msg as { id: string }).id) });
    await p;
    await flushMicrotasks();

    // Send a check; native handler returns synchronous decision in reply plus an inline event.
    const checkId = fake.conn.nextId();
    const sent = fake.conn.send({
      type: "check",
      id: checkId,
      tab_id: 7,
      subject: { kind: "web", url: "https://example.com/", title: "Example", meta: { site: null } },
    });
    expect(sent).toBe(true);

    const checkCall = fake.lastOfType("check")!;
    const decision: AppToExt = {
      type: "decision",
      reply_to: checkId,
      tab_id: 7,
      subject_key: "web:https://example.com/",
      decision: "allow",
    };
    const recheck: AppToExt = { type: "recheck", subject_keys: ["web:https://other.test/"] };
    checkCall.deferred.resolve({ reply: decision, events: [recheck] });
    await flushMicrotasks();
    expect(fake.messages).toEqual([decision, recheck]);

    // First poll resolves with unsolicited request_resolved -> immediately starts second poll.
    const poll1 = fake.lastOfType("poll")!;
    const resolved: AppToExt = { type: "request_resolved", request_id: "req-1", status: "approved" };
    poll1.deferred.resolve({ events: [resolved] });
    await flushMicrotasks();

    expect(fake.messages).toEqual([decision, recheck, resolved]);
    expect(fake.ofType("poll")).toHaveLength(2);

    // Second poll times out cleanly with empty events -> starts third poll.
    const poll2 = fake.lastOfType("poll")!;
    poll2.deferred.resolve({ events: [] });
    await flushMicrotasks();
    expect(fake.ofType("poll")).toHaveLength(3);

    fake.conn.stop();
  });

  it("correlates request() replies from direct reply, poll events, errors, and timeouts", async () => {
    const fake = new FakeNativeBridge();
    const subject = { kind: "web" as const, url: "https://blocked.test/", title: "Blocked", meta: { site: null } };

    // Before ready: send returns false, request rejects.
    expect(fake.conn.send({ type: "heartbeat", window_focused: true })).toBe(false);
    await expect(
      fake.conn.request({ type: "access_request", id: "r0", tab_id: 1, request_id: "u0", subject }),
    ).rejects.toThrow("not connected");

    // Connect.
    const p = fake.conn.start();
    const helloCall = fake.lastOfType("hello")!;
    helloCall.deferred.resolve({ reply: makeAck((helloCall.msg as { id: string }).id) });
    await p;
    await flushMicrotasks();

    // 1. Direct reply correlation.
    const id1 = fake.conn.nextId();
    const req1 = fake.conn.request({ type: "access_request", id: id1, tab_id: 1, request_id: "u1", subject });
    const ack1: AppToExt = {
      type: "access_request_ack",
      reply_to: id1,
      request_id: "u1",
      status: "pending",
      expires_at: "2026-12-06T13:00:00Z",
    };
    fake.lastOfType("access_request")!.deferred.resolve({ reply: ack1, events: [] });
    await expect(req1).resolves.toEqual(ack1);

    // 2. Reply delivered asynchronously via poll events.
    const id2 = fake.conn.nextId();
    const req2 = fake.conn.request({ type: "access_request", id: id2, tab_id: 1, request_id: "u2", subject });
    fake.lastOfType("access_request")!.deferred.resolve({ reply: null, events: [] });
    await flushMicrotasks();
    const ack2: AppToExt = {
      type: "access_request_ack",
      reply_to: id2,
      request_id: "u2",
      status: "approved",
      expires_at: "2026-12-06T13:00:00Z",
    };
    fake.lastOfType("poll")!.deferred.resolve({ events: [ack2] });
    await expect(req2).resolves.toEqual(ack2);

    // 3. Error reply rejects with error code.
    const id3 = fake.conn.nextId();
    const req3 = fake.conn.request({ type: "access_request", id: id3, tab_id: 1, request_id: "u3", subject });
    fake.lastOfType("access_request")!.deferred.resolve({
      reply: { type: "error", reply_to: id3, code: "offline", message: "Server offline" },
      events: [],
    });
    await expect(req3).rejects.toThrow("offline");

    // 4. Timeout rejects with timeout.
    const id4 = fake.conn.nextId();
    const req4 = fake.conn.request({ type: "access_request", id: id4, tab_id: 1, request_id: "u4", subject }, 2000);
    vi.advanceTimersByTime(2000);
    await expect(req4).rejects.toThrow("timeout");

    fake.conn.stop();
  });

  it("backs off on hello failures and retries until connected", async () => {
    const fake = new FakeNativeBridge();
    void fake.conn.start();
    expect(fake.ofType("hello")).toHaveLength(1);

    // Fail with native error -> retry after 500 ms.
    fake.lastOfType("hello")!.deferred.reject(new Error("native unavailable"));
    await flushMicrotasks();
    expect(fake.closedCount).toBe(0);
    expect(fake.conn.isReady()).toBe(false);

    vi.advanceTimersByTime(499);
    expect(fake.ofType("hello")).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(fake.ofType("hello")).toHaveLength(2);

    // Fail with invalid hello_ack (wrong reply_to) -> retry after 1000 ms.
    fake.lastOfType("hello")!.deferred.resolve({ reply: makeAck("wrong-id") });
    await flushMicrotasks();
    vi.advanceTimersByTime(999);
    expect(fake.ofType("hello")).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(fake.ofType("hello")).toHaveLength(3);

    // Succeed on 3rd attempt -> backoff resets.
    const hello3 = fake.lastOfType("hello")!;
    hello3.deferred.resolve({ reply: makeAck((hello3.msg as { id: string }).id) });
    await flushMicrotasks();
    expect(fake.conn.isReady()).toBe(true);

    fake.conn.stop();
  });

  it("disconnects, rejects waiters, notifies onClosed, and reconnects after a poll error", async () => {
    const fake = new FakeNativeBridge();
    const p = fake.conn.start();
    const hello1 = fake.lastOfType("hello")!;
    hello1.deferred.resolve({ reply: makeAck((hello1.msg as { id: string }).id) });
    await p;
    await flushMicrotasks();

    const pendingReq = fake.conn.request({
      type: "access_request",
      id: fake.conn.nextId(),
      tab_id: 2,
      request_id: "u-wait",
      subject: { kind: "web", url: "https://x.test/", title: "X", meta: { site: null } },
    });

    // Poll rejects -> triggers onClosed once, rejects waiter, stops heartbeats, schedules reconnect in 500 ms.
    fake.lastOfType("poll")!.deferred.reject(new Error("extension handler exited"));
    await expect(pendingReq).rejects.toThrow("closed");
    await flushMicrotasks();

    expect(fake.conn.isReady()).toBe(false);
    expect(fake.closedCount).toBe(1);

    // A stale rejection from the old access_request call must not double-trigger onClosed.
    fake.lastOfType("access_request")!.deferred.reject(new Error("stale"));
    await flushMicrotasks();
    expect(fake.closedCount).toBe(1);

    // Reconnects after 500 ms.
    vi.advanceTimersByTime(500);
    expect(fake.ofType("hello")).toHaveLength(2);
    const hello2 = fake.lastOfType("hello")!;
    hello2.deferred.resolve({ reply: makeAck((hello2.msg as { id: string }).id) });
    await flushMicrotasks();

    expect(fake.conn.isReady()).toBe(true);
    expect(fake.ofType("poll")).toHaveLength(2);

    fake.conn.stop();
  });

  it("stop() cancels timers, rejects pending requests, ignores late replies, and allows clean restart", async () => {
    const fake = new FakeNativeBridge();
    const p = fake.conn.start();
    const hello1 = fake.lastOfType("hello")!;
    hello1.deferred.resolve({ reply: makeAck((hello1.msg as { id: string }).id) });
    await p;
    await flushMicrotasks();

    const poll1 = fake.lastOfType("poll")!;
    const req = fake.conn.request({
      type: "access_request",
      id: fake.conn.nextId(),
      tab_id: 3,
      request_id: "u-stop",
      subject: { kind: "web", url: "https://y.test/", title: "Y", meta: { site: null } },
    });

    fake.conn.stop();
    await expect(req).rejects.toThrow("stopped");
    expect(fake.conn.isReady()).toBe(false);
    expect(fake.closedCount).toBe(0);

    // Late poll response after stop is ignored and does not restart polling.
    poll1.deferred.resolve({ events: [{ type: "recheck", all: true }] });
    await flushMicrotasks();
    expect(fake.messages).toEqual([]);
    expect(fake.ofType("poll")).toHaveLength(1);

    // Restart works cleanly.
    const p2 = fake.conn.start();
    const hello2 = fake.lastOfType("hello")!;
    hello2.deferred.resolve({ reply: makeAck((hello2.msg as { id: string }).id) });
    await p2;
    await flushMicrotasks();
    expect(fake.conn.isReady()).toBe(true);
    expect(fake.ofType("poll")).toHaveLength(2);

    fake.conn.stop();
  });
});

describe("parseSafariVersion", () => {
  it("extracts Safari version from iPadOS and macOS user agents", () => {
    expect(
      parseSafariVersion(
        "Mozilla/5.0 (iPad; CPU OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4.1 Mobile/15E148 Safari/604.1",
      ),
    ).toBe("17.4.1");
    expect(
      parseSafariVersion(
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15",
      ),
    ).toBe("18.0");
  });

  it("falls back to safari when Version/ is absent", () => {
    expect(parseSafariVersion("Mozilla/5.0 AppleWebKit/605.1.15")).toBe("safari");
    expect(parseSafariVersion("")).toBe("safari");
  });
});
