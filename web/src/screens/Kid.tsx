import { MessageCircle } from "lucide-react"
import { NavLink, useParams } from "react-router"
import { useGroups, useKid } from "../api/queries"
import { age } from "../lib/format"
import { useLive } from "../lib/live"
import { DecisionCheck } from "../ui/DecisionCheck"
import { KidAvatar } from "../ui/Kid"
import { KidMessageCard } from "../ui/KidMessage"
import { useMessageComposer } from "../ui/MessageComposer"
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
  const { kids } = useLive()
  const openComposer = useMessageComposer()
  const liveMessage = kids?.find((x) => x.kid.id === id)?.message ?? null
  return (
    <div style={{ "--c": k?.color } as React.CSSProperties}>
      <header className="page-head kid-head">
        {k && <KidAvatar kid={k} size={44} />}
        <h1>
          {k?.name ?? "\u00a0"}
          {k?.birthdate && <span className="kid-age num">{age(k.birthdate)}</span>}
        </h1>
        {k && (
          <button type="button" className="btn sm primary" onClick={() => openComposer({ kidIds: [k.id] })}>
            <MessageCircle size={16} />
            Message
          </button>
        )}
      </header>
      {k && liveMessage && (
        <div className="kid-msg-wrap">
          <KidMessageCard kid={k} message={liveMessage} />
        </div>
      )}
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
