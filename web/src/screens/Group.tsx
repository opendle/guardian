import { useQueryClient } from "@tanstack/react-query"
import {
  AppWindow,
  ChevronLeft,
  Globe,
  Link2,
  Plus,
  Trash2,
  CirclePlay,
  Asterisk,
  Compass,
  SquareTerminal,
  X,
  Check,
} from "lucide-react"
import { useState } from "react"
import { Link, useNavigate, useParams } from "react-router"
import { api, data } from "../api/client"
import { keys, savePolicy, setGroup, useGroups, useKids } from "../api/queries"
import type { Group, Kid, LimitIn, MatcherKind, Policy, PolicyIn } from "../api/types"
import { sameSchedule } from "../lib/schedule"
import { guessMatcherKind, MATCHER_KINDS } from "../lib/subject"
import { ActionIcon } from "../ui/actions"
import { Switch } from "../ui/controls"
import { HostIcon } from "../ui/SubjectIcon"
import { useToast } from "../ui/Toast"
import { WeekEditor } from "../ui/WeekEditor"
import { GROUP_COLORS } from "./Rules"

const KIND_ICON: Record<MatcherKind, typeof Globe> = {
  app: AppWindow,
  domain: Globe,
  url_prefix: Link2,
  url_pattern: Asterisk,
  youtube_channel: CirclePlay,
  browser: Compass,
  process: SquareTerminal,
  all: Asterisk,
}

/** Display name: the label, or the last part of a bundle ID ("com.roblox.RobloxPlayer" → "RobloxPlayer"). */
function matcherName(m: { kind: MatcherKind; value: string; label?: string | null }): string {
  if (m.label) return m.label
  if (m.kind === "all") return "All apps and sites"
  if (m.kind === "browser") return "Any browser"
  if (m.kind === "app") {
    const last =
      m.value
        .split(".")
        .filter((x) => x !== "*")
        .at(-1) ?? m.value
    return m.value.endsWith(".*") ? `${last} (all)` : last
  }
  return m.value
}

export function GroupPage() {
  const { id = "" } = useParams()
  const groups = useGroups()
  const kids = useKids()
  const g = groups.data?.find((x) => x.id === id)
  if (groups.isPending) return <div className="skeleton" style={{ height: 600 }} />
  if (!g) return <p className="muted">Group not found.</p>
  return <GroupEditor key={g.id} g={g} kids={kids.data ?? []} />
}

function GroupEditor({ g, kids }: { g: Group; kids: Kid[] }) {
  const qc = useQueryClient()
  const toast = useToast()
  const nav = useNavigate()
  const [name, setName] = useState(g.name)
  const [confirm, setConfirm] = useState(false)

  const patch = async (body: { name?: string; color?: string }) => {
    try {
      setGroup(
        qc,
        await data(api.PATCH("/api/groups/{group_id}", { params: { path: { group_id: g.id } }, body })),
      )
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
    }
  }
  const refresh = () => qc.invalidateQueries({ queryKey: keys.groups })

  const isGlobal = g.seed_key === "all" || g.matchers.some((m) => m.kind === "all")

  return (
    <div
      className={`group-layout${isGlobal ? " global" : ""}`}
      style={{ "--c": g.color } as React.CSSProperties}
    >
      <div className="group-top">
        <Link to="/rules" className="back">
          <ChevronLeft size={18} /> Rules
        </Link>
        <header className="page-head group-head">
          <ColorPick color={g.color} onPick={(c) => void patch({ color: c })} />
          {isGlobal ? (
            <h1>{g.name}</h1>
          ) : (
            <input
              className="title-input"
              value={name}
              aria-label="Group name"
              onChange={(e) => setName(e.target.value)}
              onBlur={() => name.trim() && name !== g.name && void patch({ name: name.trim() })}
              onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
            />
          )}
        </header>
      </div>

      <div className="group-policies">
        {g.policies.map((p) => (
          <PolicyEditor
            key={p.id + JSON.stringify(p)}
            p={p}
            g={g}
            kids={kids}
            multi={g.policies.length > 1}
          />
        ))}
        {g.policies.length === 0 && <PolicyEditor p={null} g={g} kids={kids} multi={false} />}
        {g.policies.length > 0 && (
          <button
            className="btn ghost add-policy"
            onClick={async () => {
              await savePolicy(null, g.id, { enabled: false, all_kids: true, schedule: [], limits: [] })
              await refresh()
            }}
          >
            <Plus size={18} /> Another schedule
          </button>
        )}
        {!isGlobal && (
          <div className="danger-zone">
            <button
              className="btn danger"
              onClick={async () => {
                if (!confirm) return setConfirm(true)
                await data(api.DELETE("/api/groups/{group_id}", { params: { path: { group_id: g.id } } }))
                await refresh()
                nav("/rules", { replace: true })
              }}
            >
              <Trash2 size={18} />
              {confirm ? `Delete ${g.name} and its rules` : "Delete group"}
            </button>
          </div>
        )}
      </div>

      {!isGlobal && <Matchers g={g} />}
    </div>
  )
}

function ColorPick({ color, onPick }: { color: string; onPick: (c: string) => void }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="colorpick">
      <button className="group-swatch big" aria-label="Color" onClick={() => setOpen(!open)} />
      {open && (
        <div className="colorpick-pop">
          {GROUP_COLORS.map((c) => (
            <button
              key={c}
              className="swatch"
              style={{ "--c": c } as React.CSSProperties}
              aria-label={c}
              onClick={() => {
                onPick(c)
                setOpen(false)
              }}
            >
              {c === color.toLowerCase() && <Check size={14} strokeWidth={3} />}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function toIn(p: Policy | null): Required<PolicyIn> {
  return {
    enabled: p?.enabled ?? true,
    all_kids: p?.all_kids ?? true,
    kid_ids: p?.kid_ids ?? [],
    schedule: (p?.schedule ?? []).map(({ weekdays, start, end, action }) => ({
      weekdays,
      start,
      end,
      action,
    })),
    limits: (p?.limits ?? []).map(({ period, challenge_after_minutes, block_after_minutes }) => ({
      period,
      challenge_after_minutes,
      block_after_minutes,
    })),
  }
}

function samePolicy(a: Required<PolicyIn>, b: Required<PolicyIn>) {
  return (
    a.all_kids === b.all_kids &&
    [...a.kid_ids].sort().join() === [...b.kid_ids].sort().join() &&
    sameSchedule(a.schedule, b.schedule) &&
    JSON.stringify(a.limits) === JSON.stringify(b.limits)
  )
}

function PolicyEditor({ p, g, kids, multi }: { p: Policy | null; g: Group; kids: Kid[]; multi: boolean }) {
  const qc = useQueryClient()
  const toast = useToast()
  const base = toIn(p)
  const [v, setV] = useState(base)
  const [busy, setBusy] = useState(false)
  const dirty = !samePolicy(v, base)

  const save = async (next = v) => {
    setBusy(true)
    try {
      await savePolicy(p?.id ?? null, g.id, next)
      await qc.invalidateQueries({ queryKey: keys.groups })
      toast({ text: "Saved", tone: "ok" })
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
    } finally {
      setBusy(false)
    }
  }
  const setEnabled = async (enabled: boolean) => {
    setV({ ...v, enabled })
    if (!p) return
    try {
      await data(
        api.PATCH("/api/policies/{policy_id}", { params: { path: { policy_id: p.id } }, body: { enabled } }),
      )
      await qc.invalidateQueries({ queryKey: keys.groups })
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
    }
  }
  const toggleKid = (id: string) => {
    const ids = v.kid_ids.includes(id) ? v.kid_ids.filter((x) => x !== id) : [...v.kid_ids, id]
    setV({ ...v, all_kids: ids.length === 0, kid_ids: ids })
  }

  return (
    <section className={`policy${v.enabled ? "" : " disabled"}`} data-testid="policy">
      <header className="policy-head">
        <label className="onoff">
          <Switch checked={v.enabled} onChange={setEnabled} label="On" />
          {v.enabled ? "On" : "Off"}
        </label>
        <div className="chips">
          <button
            className="chip sm"
            aria-pressed={v.all_kids}
            onClick={() => setV({ ...v, all_kids: true, kid_ids: [] })}
          >
            All kids
          </button>
          {kids.map((k) => (
            <button
              key={k.id}
              className="chip sm"
              aria-pressed={!v.all_kids && v.kid_ids.includes(k.id)}
              onClick={() => toggleKid(k.id)}
            >
              <span className="dot" style={{ "--c": k.color } as React.CSSProperties} />
              {k.name}
            </button>
          ))}
        </div>
        {multi && p && (
          <button
            className="icon-btn push-end"
            aria-label="Delete schedule"
            onClick={async () => {
              await data(api.DELETE("/api/policies/{policy_id}", { params: { path: { policy_id: p.id } } }))
              await qc.invalidateQueries({ queryKey: keys.groups })
            }}
          >
            <Trash2 size={18} />
          </button>
        )}
      </header>

      <WeekEditor value={v.schedule} onChange={(schedule) => setV({ ...v, schedule })} />

      <Limits value={v.limits} onChange={(limits) => setV({ ...v, limits })} />

      {dirty && (
        <div className="savebar">
          <button className="btn ghost" onClick={() => setV(base)} disabled={busy}>
            Discard
          </button>
          <button className="btn primary" onClick={() => void save()} disabled={busy}>
            Save
          </button>
        </div>
      )}
    </section>
  )
}

const PERIODS: { value: LimitIn["period"]; label: string }[] = [
  { value: "day", label: "Day" },
  { value: "week", label: "Week" },
  { value: "month", label: "Month" },
]

function MinutesInput({
  value,
  onChange,
  label,
}: {
  value: number | null | undefined
  onChange: (v: number | null) => void
  label: string
}) {
  return (
    <input
      className="input min-input num"
      type="number"
      inputMode="numeric"
      min={1}
      step={5}
      aria-label={label}
      value={value ?? ""}
      onChange={(e) => onChange(e.target.value ? Math.max(1, Number(e.target.value)) : null)}
    />
  )
}

function Limits({ value, onChange }: { value: LimitIn[]; onChange: (v: LimitIn[]) => void }) {
  const set = (i: number, p: Partial<LimitIn>) =>
    onChange(value.map((l, j) => (j === i ? { ...l, ...p } : l)))
  const free = PERIODS.find((p) => !value.some((l) => l.period === p.value))
  return (
    <div className="limits">
      {value.map((l, i) => (
        <div key={i} className="limit">
          <select
            className="select period"
            value={l.period}
            aria-label="Period"
            onChange={(e) => set(i, { period: e.target.value as LimitIn["period"] })}
          >
            {PERIODS.map((p) => (
              <option key={p.value} value={p.value}>
                {p.label === "Day" ? "Each day" : p.label === "Week" ? "Each week" : "Each month"}
              </option>
            ))}
          </select>
          <label className="limit-part challenge">
            <ActionIcon action="challenge" size={14} />
            <span>Challenge after</span>
            <MinutesInput
              label="Challenge after minutes"
              value={l.challenge_after_minutes}
              onChange={(n) => set(i, { challenge_after_minutes: n })}
            />
            <span className="faint">min</span>
          </label>
          <label className="limit-part block">
            <ActionIcon action="block" size={14} />
            <span>Block after</span>
            <MinutesInput
              label="Block after minutes"
              value={l.block_after_minutes}
              onChange={(n) => set(i, { block_after_minutes: n })}
            />
            <span className="faint">min</span>
          </label>
          <button
            className="icon-btn"
            aria-label="Remove limit"
            onClick={() => onChange(value.filter((_, j) => j !== i))}
          >
            <X size={18} />
          </button>
        </div>
      ))}
      {free && (
        <button
          className="btn ghost sm"
          onClick={() =>
            onChange([
              ...value,
              { period: free.value, challenge_after_minutes: 60, block_after_minutes: null },
            ])
          }
        >
          <Plus size={16} /> Time limit
        </button>
      )}
    </div>
  )
}

function Matchers({ g }: { g: Group }) {
  const qc = useQueryClient()
  const toast = useToast()
  const [value, setValue] = useState("")
  const [kind, setKind] = useState<MatcherKind | "auto">("auto")
  const effective = kind === "auto" ? guessMatcherKind(value) : kind
  const valueless = effective === "browser"
  const add = async () => {
    const v = valueless ? "*" : value.trim()
    if (!v) return
    try {
      await data(
        api.POST("/api/groups/{group_id}/matchers", {
          params: { path: { group_id: g.id } },
          body: { kind: effective, value: v },
        }),
      )
      setValue("")
      setKind("auto")
      await qc.invalidateQueries({ queryKey: keys.groups })
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
    }
  }
  const remove = async (id: string) => {
    await data(api.DELETE("/api/matchers/{matcher_id}", { params: { path: { matcher_id: id } } }))
    await qc.invalidateQueries({ queryKey: keys.groups })
  }
  const sorted = [...g.matchers].sort(
    (a, b) => a.kind.localeCompare(b.kind) || (a.label ?? a.value).localeCompare(b.label ?? b.value),
  )
  return (
    <section className="matchers">
      <h2>
        Apps and sites <span className="faint num">{g.matchers.length}</span>
      </h2>
      <form
        className="matcher-add"
        onSubmit={(e) => {
          e.preventDefault()
          void add()
        }}
      >
        <input
          className="input"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder={valueless ? "" : kind === "process" ? "claude" : "tiktok.com"}
          aria-label="App or site"
          disabled={valueless}
          autoCapitalize="off"
          autoCorrect="off"
          spellCheck={false}
        />
        <select
          className="select"
          value={kind}
          onChange={(e) => setKind(e.target.value as MatcherKind | "auto")}
          aria-label="Kind"
        >
          <option value="auto">
            {value.trim() ? MATCHER_KINDS.find((k) => k.kind === effective)?.label : "Kind"}
          </option>
          {MATCHER_KINDS.map((k) => (
            <option key={k.kind} value={k.kind}>
              {k.label}
            </option>
          ))}
        </select>
        <button className="btn primary" disabled={!valueless && !value.trim()} aria-label="Add">
          <Plus size={18} />
        </button>
      </form>
      <ul className="list matcher-list">
        {sorted.map((m) => {
          const Icon = KIND_ICON[m.kind]
          return (
            <li key={m.id} className="row">
              {m.kind === "domain" ? (
                <HostIcon host={m.value} size={36} />
              ) : m.kind === "app" && !m.value.endsWith(".*") ? (
                <HostIcon app={matcherName(m)} bundleId={m.value} size={36} />
              ) : (
                <span className="kind-icon">
                  <Icon size={18} />
                </span>
              )}
              <span className="grow">
                <span className="title">
                  {m.kind === "domain" ? (
                    <a
                      className="url-link title-link"
                      href={`https://${m.value}`}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {matcherName(m)}
                    </a>
                  ) : (
                    matcherName(m)
                  )}
                </span>
                {m.kind !== "browser" && matcherName(m) !== m.value && <span className="sub">{m.value}</span>}
              </span>
              <button
                className="icon-btn"
                aria-label={`Remove ${m.label ?? m.value}`}
                onClick={() => void remove(m.id)}
              >
                <X size={16} />
              </button>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
