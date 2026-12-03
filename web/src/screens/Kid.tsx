import { NavLink, useParams } from "react-router"
import { useGroups, useKid } from "../api/queries"
import { age } from "../lib/format"
import { DecisionCheck } from "../ui/DecisionCheck"
import { KidAvatar } from "../ui/Kid"
import { KidDevices } from "./KidDevices"
import { KidProfile } from "./KidProfile"
import { KidStats } from "./KidStats"
import { KidTimeline } from "./KidTimeline"

const TABS = [
  { tab: "", label: "Timeline" },
  { tab: "stats", label: "Stats" },
  { tab: "check", label: "Check" },
  { tab: "devices", label: "Devices" },
  { tab: "profile", label: "Profile" },
]

export function KidPage() {
  const { id = "", tab = "" } = useParams()
  const kid = useKid(id)
  const k = kid.data
  const groups = useGroups()
  return (
    <div style={{ "--c": k?.color } as React.CSSProperties}>
      <header className="page-head kid-head">
        {k && <KidAvatar kid={k} size={44} />}
        <h1>
          {k?.name ?? " "}
          {k?.birthdate && <span className="kid-age num">{age(k.birthdate)}</span>}
        </h1>
      </header>
      <nav className="tabs" aria-label="Kid">
        {TABS.map((t) => (
          <NavLink key={t.tab} to={`/kids/${id}${t.tab ? "/" + t.tab : ""}`} end className="tab">
            {t.label}
          </NavLink>
        ))}
      </nav>
      {tab === "" && <KidTimeline kidId={id} />}
      {tab === "stats" && <KidStats kidId={id} />}
      {tab === "check" && (
        <div className="kid-check">
          <DecisionCheck kids={[]} groups={groups.data ?? []} kidId={id} />
        </div>
      )}
      {tab === "devices" && <KidDevices kidId={id} />}
      {tab === "profile" && k && <KidProfile kid={k} />}
    </div>
  )
}
