import { useQueryClient } from "@tanstack/react-query"
import { Check, LockKeyhole, LockOpen, Pencil, ShieldBan } from "lucide-react"
import { useState } from "react"
import { api, data } from "../api/client"
import { keys, useDevices, useGroups, useKids } from "../api/queries"
import type { Kid } from "../api/types"
import { clock, getZone, localDate, minutesLabel, shortDay, zonedTime } from "../lib/format"
import { useLive, useNow } from "../lib/live"
import { KidPicker } from "./Kid"
import { Sheet } from "./Sheet"
import { useToast } from "./Toast"

type Focus = NonNullable<Kid["focus"]>
const periods = [15, 30, 45, 60, 120, 240]

function endLabel(date: Date) {
  const day = localDate(date)
  return day === localDate() ? clock(date) : `${shortDay(day)}, ${clock(date)}`
}

function inputTime(date: Date) {
  return `${localDate(date)}T${clock(date)}`
}

function Periods({ minutes, choose }: { minutes: number | null; choose: (minutes: number) => void }) {
  return (
    <div className="periods" role="group" aria-label="Duration">
      {periods.map((m) => (
        <button
          type="button"
          className="btn num"
          key={m}
          aria-pressed={minutes === m}
          onClick={() => choose(m)}
        >
          {minutesLabel(m)}
        </button>
      ))}
    </div>
  )
}

export function UnlockButton({ kid }: { kid: Kid }) {
  const [open, setOpen] = useState(false)
  const [minutes, setMinutes] = useState(30)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const qc = useQueryClient()
  const toast = useToast()
  const { kids, setAccess, skew, conn } = useLive()
  const live = conn === "open" && kids?.find((x) => x.kid.id === kid.id)
  const fallback = useDevices(kid.id, !live)
  const devices = live ? live.devices : fallback.data
  const now = useNow() + skew
  const active = devices?.filter((d) => d.unlocked_until && Date.parse(d.unlocked_until) > now) ?? []
  const blocked = kid.focus && Date.parse(kid.focus.ends_at) > now
  const unlock = async (end: boolean) => {
    if (busy) return
    setBusy(true)
    try {
      const params = { path: { kid_id: kid.id } }
      if (end) {
        await api.DELETE("/api/kids/{kid_id}/unlock", { params })
        setAccess(kid.id, { unlocked: [] })
        toast({ text: "Unlock ended", tone: "ok" })
      } else {
        const unlocked = await data(api.POST("/api/kids/{kid_id}/unlock", { params, body: { minutes } }))
        setAccess(kid.id, { focus: null, unlocked })
        toast({
          text: `${unlocked.length === 1 ? unlocked[0]!.name : kid.name} unlocked for ${minutesLabel(minutes)}`,
          tone: "ok",
        })
      }
      void qc.invalidateQueries({ queryKey: keys.kids })
      void qc.invalidateQueries({ queryKey: ["devices"] })
      setOpen(false)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button
        className={`btn sm${active.length ? " unlocked" : ""}`}
        disabled={
          devices && !devices.some((d) => d.paired_at && d.status !== "unpaired" && d.status !== "revoked")
        }
        onClick={() => {
          setError("")
          setMinutes(30)
          setOpen(true)
        }}
      >
        <LockOpen size={16} />
        {active.length ? "Unlocked" : "Unlock"}
      </button>
      <Sheet open={open} title={`Unlock all devices for ${kid.name}`} onClose={() => setOpen(false)}>
        <div className="form">
          {!!active.length && (
            <div className="unlock-list">
              {active.map((d) => (
                <div key={d.id}>
                  <strong>{d.name}</strong>
                  <span className="num">Until {endLabel(new Date(d.unlocked_until!))}</span>
                </div>
              ))}
              <button className="btn danger" disabled={busy} onClick={() => unlock(true)}>
                <LockKeyhole size={17} />
                End unlock
              </button>
            </div>
          )}
          <Periods minutes={minutes} choose={setMinutes} />
          {error && (
            <p className="error-line" role="alert">
              {error}
            </p>
          )}
          <button className="btn primary" disabled={busy} onClick={() => unlock(false)}>
            <LockOpen size={17} />
            {blocked ? "End block and unlock" : "Unlock"} for {minutesLabel(minutes)}
          </button>
        </div>
      </Sheet>
    </>
  )
}

export function BlockButton({ kidIds }: { kidIds: string[] }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button className="btn sm" onClick={() => setOpen(true)}>
        <ShieldBan size={16} />
        Block except…
      </button>
      {open && <FocusSheet initialIds={kidIds} onClose={() => setOpen(false)} />}
    </>
  )
}

export function ActiveBlock({ kid }: { kid: Kid }) {
  const [open, setOpen] = useState(false)
  const groups = useGroups()
  const now = useNow()
  const { skew } = useLive()
  if (!kid.focus) return null
  const end = new Date(kid.focus.ends_at)
  if (end.getTime() <= now + skew) return null
  const names = kid.focus.group_ids.map((id) => groups.data?.find((g) => g.id === id)?.name).filter(Boolean)
  return (
    <>
      <button className="active-block" onClick={() => setOpen(true)}>
        <LockKeyhole size={20} />
        <span>
          <strong>Blocked until {endLabel(end)}</strong>
          {!!names.length && <span>Except {names.join(", ")}</span>}
        </span>
        <Pencil size={16} />
      </button>
      {open && <FocusSheet initialIds={[kid.id]} editing={kid.focus} onClose={() => setOpen(false)} />}
    </>
  )
}

function FocusSheet({
  initialIds,
  editing,
  onClose,
}: {
  initialIds: string[]
  editing?: Focus
  onClose: () => void
}) {
  const { skew, setAccess } = useLive()
  const now = useNow() + skew
  const kids = useKids()
  const groups = useGroups()
  const qc = useQueryClient()
  const [kidIds, setKidIds] = useState(initialIds)
  const [selected, setSelected] = useState(editing?.group_ids ?? [])
  const [minutes, setMinutes] = useState<number | null>(editing ? null : 60)
  const [custom, setCustom] = useState(editing ? inputTime(new Date(editing.ends_at)) : "")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)

  const choices = (groups.data ?? [])
    .filter((g) => g.seed_key !== "all" && !g.matchers.some((m) => m.kind === "all"))
    .sort((a, b) => Number(!!editing?.group_ids.includes(b.id)) - Number(!!editing?.group_ids.includes(a.id)))
  const groupIds = selected.filter((id) => choices.some((g) => g.id === id))
  const recipients = (kids.data ?? []).filter((k) => kidIds.includes(k.id))
  const original = editing && new Date(editing.ends_at)
  const end =
    minutes !== null
      ? new Date(now + minutes * 60_000)
      : original && custom === inputTime(original)
        ? original
        : zonedTime(custom)
  const valid =
    Number.isFinite(end.getTime()) && end.getTime() > now && (minutes !== null || inputTime(end) === custom)
  const canSave = !busy && valid && recipients.length > 0 && groupIds.length > 0
  const zone = getZone() !== Intl.DateTimeFormat().resolvedOptions().timeZone ? getZone() : ""
  const toggle = (id: string) =>
    setSelected((xs) => (xs.includes(id) ? xs.filter((x) => x !== id) : [...xs, id]))

  const save = async (remove: boolean) => {
    if (busy || (!remove && !canSave)) return
    setBusy(true)
    try {
      if (remove) {
        const id = initialIds[0]!
        await api.DELETE("/api/kids/{kid_id}/focus", { params: { path: { kid_id: id } } })
        setAccess(id, { focus: null })
      } else {
        const updated = await data(
          api.PUT("/api/focus", {
            body: {
              kid_ids: recipients.map((k) => k.id),
              group_ids: groupIds,
              ends_at: end.toISOString(),
            },
          }),
        )
        for (const k of updated) setAccess(k.id, { focus: k.focus ?? null, unlocked: [] })
      }
      void qc.invalidateQueries({ queryKey: keys.kids })
      void qc.invalidateQueries({ queryKey: ["devices"] })
      onClose()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet
      open
      wide
      onClose={onClose}
      title={editing ? `Edit block for ${recipients[0]?.name ?? ""}` : "Block everything except…"}
    >
      <div className="focus-form">
        {!editing && <KidPicker kids={kids.data ?? []} selected={kidIds} onChange={setKidIds} />}
        <div className="focus-options">
          <div className="field">
            <h3>Allowed groups</h3>
            <div className="focus-groups" role="group" aria-label="Allowed groups">
              {choices.map((g) => (
                <button
                  key={g.id}
                  type="button"
                  aria-pressed={selected.includes(g.id)}
                  onClick={() => toggle(g.id)}
                >
                  <span className="dot" style={{ "--c": g.color } as React.CSSProperties} />
                  <span>{g.name}</span>
                  {selected.includes(g.id) && <Check size={17} strokeWidth={2.5} />}
                </button>
              ))}
              {groups.isPending && <div className="skeleton" style={{ height: 160 }} />}
              {groups.data && !choices.length && <p>No groups available</p>}
            </div>
          </div>
          <div className="focus-time">
            <div className="field">
              <h3>Duration</h3>
              <Periods minutes={minutes} choose={setMinutes} />
            </div>
            <div className="field">
              <label htmlFor="focus-end">End time{zone && ` · ${zone}`}</label>
              <input
                id="focus-end"
                type="datetime-local"
                className="input"
                value={minutes === null ? custom : inputTime(end)}
                min={inputTime(new Date(now))}
                onChange={(e) => {
                  setCustom(e.target.value)
                  setMinutes(null)
                }}
              />
              {!valid && (
                <p className="error-line" role="alert">
                  Select a future date and time.
                </p>
              )}
              {editing && (
                <div className="focus-adjust">
                  {[-15, 15].map((m) => (
                    <button
                      type="button"
                      key={m}
                      className="btn sm"
                      disabled={!Number.isFinite(end.getTime()) || end.getTime() + m * 60_000 <= now}
                      onClick={() => {
                        setCustom(inputTime(new Date(end.getTime() + m * 60_000)))
                        setMinutes(null)
                      }}
                    >
                      {m < 0 ? "−" : "+"}15 min
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
        {(error || groups.error || kids.error) && (
          <p className="error-line" role="alert">
            {error || groups.error?.message || kids.error?.message}
          </p>
        )}
        <div className="focus-actions">
          {editing && (
            <button className="btn danger" disabled={busy} onClick={() => save(true)}>
              End block
            </button>
          )}
          <button className="btn primary" disabled={!canSave} onClick={() => save(false)}>
            {editing ? "Save changes" : "Start block"}
          </button>
        </div>
      </div>
    </Sheet>
  )
}
