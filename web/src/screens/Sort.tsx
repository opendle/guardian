import { useQuery } from "@tanstack/react-query"
import { ChevronLeft, PartyPopper } from "lucide-react"
import { useState } from "react"
import { Link } from "react-router"
import { api, data } from "../api/client"
import { keys, useKids } from "../api/queries"
import type { Unknown } from "../api/types"
import { ago, dur } from "../lib/format"
import { Empty } from "../ui/controls"
import { GroupPicker } from "../ui/GroupPicker"
import { KidAvatar } from "../ui/Kid"
import { Sheet } from "../ui/Sheet"
import { HostIcon } from "../ui/SubjectIcon"

function UIcon({ u, size = 42 }: { u: Unknown; size?: number }) {
  const m = u.matcher
  if (m.kind === "app") return <HostIcon app={m.label} bundleId={m.value} size={size} />
  return <HostIcon host={m.kind === "domain" ? m.value : "www.youtube.com"} size={size} />
}

export function SortPage() {
  const q = useQuery({
    queryKey: keys.unknown,
    queryFn: () => data(api.GET("/api/unknown", { params: { query: { days: 14 } } })),
  })
  const kids = useKids()
  const [open, setOpen] = useState<Unknown | null>(null)
  const [done, setDone] = useState<string[]>([])
  const items = (q.data ?? []).filter((u) => !done.includes(u.matcher.kind + u.matcher.value))
  return (
    <>
      <Link to="/rules" className="back">
        <ChevronLeft size={18} /> Rules
      </Link>
      <header className="page-head">
        <h1>Not in any group</h1>
      </header>
      {q.isPending ? (
        <div className="skeleton" style={{ height: 400 }} />
      ) : items.length === 0 ? (
        <Empty icon={<PartyPopper size={40} />} title="All sorted" />
      ) : (
        <div className="list sort-list">
          {items.map((u) => (
            <button key={u.matcher.kind + u.matcher.value} className="row" onClick={() => setOpen(u)}>
              <UIcon u={u} />
              <span className="grow">
                <span className="title">
                  {u.matcher.label}
                  {u.matcher.kind === "youtube_channel" && <span className="kind-word">channel</span>}
                </span>
                <span className="sub">{u.example ?? ago(u.last_seen_at)}</span>
              </span>
              <span className="sort-meta">
                <span className="num">{dur(u.seconds)}</span>
                <span className="sort-kids">
                  {u.kid_ids.map((id) => {
                    const k = kids.data?.find((x) => x.id === id)
                    return k ? <KidAvatar key={id} kid={k} size={18} /> : null
                  })}
                </span>
              </span>
            </button>
          ))}
        </div>
      )}
      <Sheet open={!!open} onClose={() => setOpen(null)} title={open?.matcher.label ?? ""}>
        {open && (
          <GroupPicker
            matcher={{ kind: open.matcher.kind, value: open.matcher.value, label: open.matcher.label }}
            onDone={() => {
              setDone([...done, open.matcher.kind + open.matcher.value])
              setOpen(null)
            }}
          />
        )}
      </Sheet>
    </>
  )
}
