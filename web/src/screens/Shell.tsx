import { Inbox, MessageCircle, Radio, Settings, SlidersHorizontal } from "lucide-react"
import type { ReactNode } from "react"
import { NavLink } from "react-router"
import { useRequests } from "../api/queries"
import { useLive } from "../lib/live"
import { KidAvatar } from "../ui/Kid"
import { protection } from "./status"

const NAV = [
  { to: "/", label: "Live", icon: Radio, end: true },
  { to: "/requests", label: "Requests", icon: Inbox, end: false },
  { to: "/rules", label: "Rules", icon: SlidersHorizontal, end: false },
  { to: "/settings", label: "Settings", icon: Settings, end: false },
]

export function Shell({ children }: { children: ReactNode }) {
  const pending = useRequests("pending").data?.length ?? 0
  const { kids } = useLive()
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <img src="/favicon.svg" alt="" />
          Guardian
        </div>
        <nav aria-label="Main">
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end} className="navlink">
              <Icon size={19} strokeWidth={2.1} />
              {label}
              {to === "/requests" && pending > 0 && <span className="badge">{pending}</span>}
            </NavLink>
          ))}
        </nav>
        {kids && kids.length > 0 && (
          <nav className="kids-nav" aria-label="Kids">
            {kids.map((k) => {
              const p = protection(k.devices)
              return (
                <NavLink key={k.kid.id} to={`/kids/${k.kid.id}`} className="navlink">
                  <KidAvatar kid={k.kid} size={24} />
                  {k.kid.name}
                  <span className="kid-nav-end">
                    {k.message?.status === "replied" && (
                      <MessageCircle
                        size={14}
                        strokeWidth={2.4}
                        style={{ color: k.kid.color }}
                        aria-label="Replied"
                      />
                    )}
                    {p.tone !== "ok" && p.tone !== "idle" && (
                      <span className={`dot tone-${p.tone}`} title={p.label} />
                    )}
                  </span>
                </NavLink>
              )
            })}
          </nav>
        )}
      </aside>
      <main className="main">{children}</main>
      <nav className="tabbar" aria-label="Main">
        {NAV.map(({ to, label, icon: Icon, end }) => (
          <NavLink key={to} to={to} end={end}>
            <Icon size={22} strokeWidth={2} />
            {label}
            {to === "/requests" && pending > 0 && <span className="badge">{pending}</span>}
          </NavLink>
        ))}
      </nav>
    </div>
  )
}
