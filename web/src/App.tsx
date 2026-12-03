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
    if (!("serviceWorker" in navigator)) return
    const on = (e: MessageEvent) => {
      const d = e.data as { type?: string; url?: string }
      if (d?.type === "navigate" && d.url) nav(new URL(d.url, location.origin).pathname)
    }
    navigator.serviceWorker.addEventListener("message", on)
    return () => navigator.serviceWorker.removeEventListener("message", on)
  }, [nav])

  if (me.isPending) return <div className="boot" />
  if (!me.data) return <SignIn />
  return (
    <LiveProvider>
      <Shell>
        <Outlet />
      </Shell>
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
