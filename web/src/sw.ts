/// <reference lib="webworker" />
import type { PushPayload } from "./api/types"
import { planClick } from "./lib/pushAction"

declare const self: ServiceWorkerGlobalScope

const SHELL = "pc-shell-v3"
const ASSETS = "pc-assets-v2"
const NAV = "pc-nav-v1"
const NAV_KEY = "/__pending_nav"
const PRECACHE = ["/", "/manifest.webmanifest", "/icon-192.png", "/apple-touch-icon.png"]

self.addEventListener("install", (e) => {
  e.waitUntil(
    caches
      .open(SHELL)
      .then((c) => c.addAll(PRECACHE))
      .then(() => self.skipWaiting()),
  )
})

self.addEventListener("activate", (e) => {
  e.waitUntil(
    (async () => {
      for (const k of await caches.keys())
        if (k !== SHELL && k !== ASSETS && k !== NAV) await caches.delete(k)
      await self.clients.claim()
    })(),
  )
})

self.addEventListener("fetch", (e) => {
  const req = e.request
  if (req.method !== "GET") return
  const url = new URL(req.url)
  if (url.origin !== location.origin) return
  if (/^\/(api|updates|healthz|install\.sh)(\/|$)/.test(url.pathname)) return
  if (req.mode === "navigate") {
    // Network first: deploys show at once; the cached shell opens offline.
    e.respondWith(
      fetch(req)
        .then((res) => {
          // Clone now: the page reads the body once the response is returned.
          if (res.ok) {
            const copy = res.clone()
            void caches.open(SHELL).then((c) => c.put("/", copy))
          }
          return res
        })
        .catch(async () => (await caches.match("/")) ?? Response.error()),
    )
    return
  }
  if (url.pathname.startsWith("/assets/")) {
    e.respondWith(
      caches.match(req).then(
        (hit) =>
          hit ??
          fetch(req).then((res) => {
            if (res.ok) {
              const copy = res.clone()
              void caches.open(ASSETS).then((c) => c.put(req, copy))
            }
            return res
          }),
      ),
    )
  }
})

self.addEventListener("push", (e) => {
  let p: PushPayload
  try {
    p = e.data?.json() as PushPayload
  } catch {
    return
  }
  if (!p) return
  const opts: NotificationOptions & { actions?: { action: string; title: string }[]; renotify?: boolean } = {
    body: p.body,
    tag: p.tag,
    data: p,
    icon: "/icon-192.png",
    badge: "/badge.png",
    renotify: true,
  }
  if (p.actions?.length && "actions" in Notification.prototype) opts.actions = p.actions
  e.waitUntil(self.registration.showNotification(p.title, opts))
})

async function call(path: string, body?: unknown): Promise<boolean> {
  try {
    const res = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    return res.ok
  } catch {
    return false
  }
}

async function open(url: string) {
  const target = new URL(url, self.location.origin).href
  try {
    const c = await caches.open(NAV)
    await c.put(NAV_KEY, new Response(JSON.stringify({ url: target, at: Date.now() })))
  } catch {
    // Ignore storage errors.
  }
  const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true })
  const win = wins.find((w) => new URL(w.url).origin === self.location.origin)
  if (win) {
    try {
      await win.focus()
    } catch {
      // Ignore focus errors.
    }
    win.postMessage({ type: "navigate", url: target })
    if (new URL(win.url).href !== target && typeof win.navigate === "function") {
      try {
        await win.navigate(target)
      } catch {
        // Fall back to postMessage / pending nav cache.
      }
    }
    return
  }
  await self.clients.openWindow(target)
}

self.addEventListener("notificationclick", (e) => {
  const p = e.notification.data as PushPayload | undefined
  e.notification.close()
  if (!p) return
  e.waitUntil(
    (async () => {
      const plan = planClick(p, e.action)
      if ("open" in plan) return open(plan.open)
      // Action button: no window. If the call fails (signed out, expired), open the page instead.
      if (!(await call(plan.call.path, plan.call.body))) await open(plan.fallback)
    })(),
  )
})

self.addEventListener("pushsubscriptionchange", (e) => {
  const ev = e as Event & { waitUntil(p: Promise<unknown>): void }
  ev.waitUntil(
    (async () => {
      const res = await fetch("/api/push/key", { credentials: "same-origin" })
      if (!res.ok) return
      const { public_key } = (await res.json()) as { public_key: string }
      const pad = "=".repeat((4 - (public_key.length % 4)) % 4)
      const raw = atob((public_key + pad).replace(/-/g, "+").replace(/_/g, "/"))
      const key = Uint8Array.from(raw, (c) => c.charCodeAt(0))
      const sub = await self.registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: key,
      })
      const j = sub.toJSON()
      await call("/api/push/subscriptions", { endpoint: sub.endpoint, keys: j.keys })
    })(),
  )
})
