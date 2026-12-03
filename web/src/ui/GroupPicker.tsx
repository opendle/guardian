import { useQueryClient } from "@tanstack/react-query"
import { Check, Plus } from "lucide-react"
import { useState } from "react"
import { api, data } from "../api/client"
import { keys, useGroups } from "../api/queries"
import type { MatcherIn } from "../api/types"
import { useToast } from "./Toast"

/** Tap a group to add the matcher to it. */
export function GroupPicker({ matcher, onDone }: { matcher: MatcherIn; onDone?: (groupId: string) => void }) {
  const groups = useGroups()
  const qc = useQueryClient()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [name, setName] = useState("")
  const [creating, setCreating] = useState(false)
  const has = (gid: string) =>
    groups.data
      ?.find((g) => g.id === gid)
      ?.matchers.some((m) => m.kind === matcher.kind && m.value === matcher.value)

  const finish = (gid: string, gname: string) => {
    void qc.invalidateQueries({ queryKey: keys.groups })
    void qc.invalidateQueries({ queryKey: keys.unknown })
    void qc.invalidateQueries({ queryKey: ["timeline"] })
    toast({ text: `${matcher.label ?? matcher.value} added to ${gname}`, tone: "ok" })
    onDone?.(gid)
  }
  const add = async (gid: string, gname: string) => {
    setBusy(true)
    try {
      await data(
        api.POST("/api/groups/{group_id}/matchers", { params: { path: { group_id: gid } }, body: matcher }),
      )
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
      const g = await data(api.POST("/api/groups", { body: { name: name.trim(), matchers: [matcher] } }))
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
