import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { useEffect } from "react"
import { createBrowserRouter, Navigate, Outlet, RouterProvider, useNavigate, useParams } from "react-router"
import { setUnauthorizedHandler, ApiError } from "./api/client"
import { keys, useDevices, useMe, useSettings } from "./api/queries"
import { setZone } from "./lib/format"
import { LiveProvider } from "./lib/live"
import { Shell } from "./screens/Shell"
import { SignIn, Invite } from "./screens/Auth"
import { InstallPage } from "./screens/Install"
import { LivePage } from "./screens/Live"
import { RequestsPage } from "./screens/Requests"
import { KidPage } from "./screens/Kid"
import { RulesPage } from "./screens/Rules"
import { GroupPage } from "./screens/Group"
import { SortPage } from "./screens/Sort"
import { SettingsPage } from "./screens/Settings"
import { MessageComposerProvider } from "./ui/MessageComposer"
import { ToastProvider } from "./ui/Toast"

const qc = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (n, e) => !(e instanceof ApiError && e.status < 500) && n < 2,
      refetchOnWindowFocus: true,
      staleTime: 10_000,
    },
  },
})

setUnauthorizedHandler(() => qc.setQueryData(keys.me, null))

function Authed() {
  const me = useMe()
  const settings = useSettings()
  setZone(settings.data?.timezone)
  const nav = useNavigate()

  // Service worker asks to open a deep link (notification tap).
  useEffect(() => {
    const go = (raw: string) => {
      const u = new URL(raw, location.origin)
      const dest = u.pathname + u.search + u.hash
      if (dest !== location.pathname + location.search + location.hash) nav(dest)
    }
    const consumePending = async () => {
      if (!("caches" in window)) return
      try {
        const c = await caches.open("pc-nav-v1")
        const hit = await c.match("/__pending_nav")
        if (!hit) return
        await c.delete("/__pending_nav")
        const data = (await hit.json()) as { url?: string; at?: number }
        if (data.url && (!data.at || Date.now() - data.at < 30_000)) go(data.url)
      } catch {
        // Ignore storage errors.
      }
    }
    void consumePending()
    const onVis = () => {
      if (document.visibilityState === "visible") void consumePending()
    }
    const onFocus = () => void consumePending()
    document.addEventListener("visibilitychange", onVis)
    window.addEventListener("focus", onFocus)
    const onMsg = (e: MessageEvent) => {
      const d = e.data as { type?: string; url?: string }
      if (d?.type === "navigate" && d.url) {
        if ("caches" in window) void caches.open("pc-nav-v1").then((c) => c.delete("/__pending_nav"))
        go(d.url)
      }
    }
    if ("serviceWorker" in navigator) navigator.serviceWorker.addEventListener("message", onMsg)
    return () => {
      document.removeEventListener("visibilitychange", onVis)
      window.removeEventListener("focus", onFocus)
      if ("serviceWorker" in navigator) navigator.serviceWorker.removeEventListener("message", onMsg)
    }
  }, [nav])

  if (me.isPending) return <div className="boot" />
  if (!me.data) return <SignIn />
  return (
    <LiveProvider>
      <MessageComposerProvider>
        <Shell>
          <Outlet />
        </Shell>
      </MessageComposerProvider>
    </LiveProvider>
  )
}

/** Push deep link /devices/{id} → the kid's devices tab. */
function DeviceRedirect() {
  const { id = "" } = useParams()
  const devices = useDevices()
  const d = devices.data?.find((x) => x.id === id)
  if (devices.isPending) return null
  return <Navigate to={d ? `/kids/${d.kid_id}/devices#${d.id}` : "/"} replace />
}

function Root() {
  return (
    <ToastProvider>
      <Outlet />
    </ToastProvider>
  )
}

const router = createBrowserRouter([
  {
    element: <Root />,
    children: [
      { path: "/invite/:token", element: <Invite /> },
      { path: "/install", element: <InstallPage /> },
      {
        element: <Authed />,
        children: [
          { path: "/", element: <LivePage /> },
          { path: "/requests", element: <RequestsPage /> },
          { path: "/requests/:id", element: <RequestsPage /> },
          { path: "/kids/:id", element: <KidPage /> },
          { path: "/kids/:id/:tab", element: <KidPage /> },
          { path: "/devices/:id", element: <DeviceRedirect /> },
          { path: "/rules", element: <RulesPage /> },
          { path: "/rules/sort", element: <SortPage /> },
          { path: "/rules/:id", element: <GroupPage /> },
          { path: "/settings", element: <SettingsPage /> },
          { path: "*", element: <Navigate to="/" replace /> },
        ],
      },
    ],
  },
])

export function App() {
  return (
    <QueryClientProvider client={qc}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  )
}
