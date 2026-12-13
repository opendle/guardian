import { useQueryClient } from "@tanstack/react-query"
import { Check, Plus } from "lucide-react"
import { useState } from "react"
import { api, data } from "../api/client"
import { keys, useGroups } from "../api/queries"
import type { MatcherIn } from "../api/types"
import { useToast } from "./Toast"

/** Tap a group to add the matcher (or all `matchers`) to it. */
export function GroupPicker({
  matcher,
  matchers,
  onDone,
}: {
  matcher?: MatcherIn
  matchers?: MatcherIn[]
  onDone?: (groupId: string) => void
}) {
  const ms = matchers ?? (matcher ? [matcher] : [])
  const groups = useGroups()
  const qc = useQueryClient()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [name, setName] = useState("")
  const [creating, setCreating] = useState(false)
  const has = (gid: string) => {
    const g = groups.data?.find((x) => x.id === gid)
    return !!g && ms.every((m) => g.matchers.some((x) => x.kind === m.kind && x.value === m.value))
  }

  const finish = (gid: string, gname: string) => {
    void qc.invalidateQueries({ queryKey: keys.groups })
    void qc.invalidateQueries({ queryKey: keys.unknown })
    void qc.invalidateQueries({ queryKey: ["timeline"] })
    const what = ms.length === 1 ? (ms[0]!.label ?? ms[0]!.value) : `${ms.length} items`
    toast({ text: `${what} added to ${gname}`, tone: "ok" })
    onDone?.(gid)
  }
  const add = async (gid: string, gname: string) => {
    setBusy(true)
    try {
      for (const m of ms) {
        const r = await api.POST("/api/groups/{group_id}/matchers", {
          params: { path: { group_id: gid } },
          body: m,
        })
        if (r.response.status !== 409) await data(Promise.resolve(r))
      }
      finish(gid, gname)
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
    } finally {
      setBusy(false)
    }
  }
  const create = async () => {
    if (!name.trim()) return
    setBusy(true)
    try {
      const g = await data(api.POST("/api/groups", { body: { name: name.trim(), matchers: ms } }))
      finish(g.id, g.name)
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="gpick">
      {groups.data?.map((g) => {
        if (g.seed_key === "all" || g.matchers.some((m) => m.kind === "all")) return null
        const on = has(g.id)
        return (
          <button
            key={g.id}
            className="gpick-item"
            style={{ "--c": g.color } as React.CSSProperties}
            disabled={busy || on}
            onClick={() => add(g.id, g.name)}
          >
            <span className="dot" />
            {g.name}
            {on && <Check size={16} />}
          </button>
        )
      })}
      {creating ? (
        <form
          className="gpick-new"
          onSubmit={(e) => {
            e.preventDefault()
            void create()
          }}
        >
          <input
            className="input"
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Group name"
            aria-label="Group name"
          />
          <button className="btn primary" disabled={busy || !name.trim()}>
            Create
          </button>
        </form>
      ) : (
        <button className="gpick-item new" onClick={() => setCreating(true)}>
          <Plus size={16} /> New group
        </button>
      )}
    </div>
  )
}
