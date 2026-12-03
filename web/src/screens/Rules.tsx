import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ChevronRight, Plus, Search } from "lucide-react"
import { useState } from "react"
import { Link, useNavigate } from "react-router"
import { api, data } from "../api/client"
import { keys, useGroups, useKids, useSettings, useSettingsMutation } from "../api/queries"
import type { Action, Group, Kid, Trace } from "../api/types"
import { minutesLabel } from "../lib/format"
import { weekdaysLabel } from "../lib/schedule"
import { parseTarget } from "../lib/subject"
import { ActionIcon, ACTION_LABEL, ACTIONS } from "../ui/actions"
import { Segmented } from "../ui/controls"
import { Explain } from "../ui/Explain"
import { Sheet } from "../ui/Sheet"
import { HostIcon } from "../ui/SubjectIcon"
import { WeekGlyph } from "../ui/WeekGlyph"
import { useToast } from "../ui/Toast"

export function RulesPage() {
  const groups = useGroups()
  const kids = useKids()
  const [creating, setCreating] = useState(false)
  return (
    <>
      <header className="page-head">
        <h1>Rules</h1>
        <button className="btn sm" onClick={() => setCreating(true)}>
          <Plus size={16} /> New group
        </button>
      </header>
      <div className="rules-layout">
        <div className="rules-main">
          <SortLink />
          <section className="section">
            <h2>Groups</h2>
            {groups.isPending ? (
              <div className="skeleton" style={{ height: 400 }} />
            ) : (
              <div
                className="list split"
                style={{ "--rows": Math.ceil((groups.data?.length ?? 0) / 2) } as React.CSSProperties}
              >
                {groups.data?.map((g) => (
                  <GroupRow key={g.id} g={g} kids={kids.data ?? []} />
                ))}
              </div>
            )}
          </section>
          <Defaults />
        </div>
        <aside className="rules-side">
          <Preview kids={kids.data ?? []} groups={groups.data ?? []} />
        </aside>
      </div>
      <NewGroup open={creating} onClose={() => setCreating(false)} />
    </>
  )
}

function SortLink() {
  const unknown = useQuery({
    queryKey: keys.unknown,
    queryFn: () => data(api.GET("/api/unknown", { params: { query: { days: 7 } } })),
  })
  const n = unknown.data?.length ?? 0
  if (!n) return null
  return (
    <Link to="/rules/sort" className="sort-link">
      <span className="sort-icons">
        {unknown.data!.slice(0, 3).map((u) => (
          <HostIcon
            key={u.matcher.kind + u.matcher.value}
            size={30}
            host={
              u.matcher.kind === "domain"
                ? u.matcher.value
                : u.matcher.kind === "youtube_channel"
                  ? "www.youtube.com"
                  : undefined
            }
            app={u.matcher.kind === "app" ? u.matcher.label : undefined}
          />
        ))}
      </span>
      <span className="grow">
        <b>Not in any group</b>
      </span>
      <span className="badge neutral num">{n}</span>
      <ChevronRight size={18} className="faint" />
    </Link>
  )
}

function limitText(g: Group) {
  const out: { a: Action; t: string }[] = []
  for (const p of g.policies)
    for (const l of p.limits) {
      const per = { day: "a day", week: "a week", month: "a month" }[l.period]
      if (l.challenge_after_minutes)
        out.push({ a: "challenge", t: `Challenge after ${minutesLabel(l.challenge_after_minutes)} ${per}` })
      if (l.block_after_minutes)
        out.push({ a: "block", t: `Block after ${minutesLabel(l.block_after_minutes)} ${per}` })
    }
  return out
}

function scheduleText(g: Group) {
  const seen = new Map<string, { a: Action; t: string }>()
  for (const p of g.policies)
    for (const e of p.schedule) {
      const all = e.start === "00:00" && e.end === "00:00"
      const days = (e.weekdays ?? 127) === 127 ? "" : ` ${weekdaysLabel(e.weekdays ?? 127)}`
      const t = `${ACTION_LABEL[e.action]} ${all ? "all day" : `${e.start}–${e.end === "00:00" ? "24:00" : e.end}`}${days}`
      seen.set(t, { a: e.action, t })
    }
  return [...seen.values()]
}

function GroupRow({ g, kids }: { g: Group; kids: Kid[] }) {
  const on = g.policies.filter((p) => p.enabled)
  const schedule = on.flatMap((p) => p.schedule)
  const simple = on.length ? scheduleText({ ...g, policies: on }) : []
  const limits = on.length
    ? [...(simple.length <= 2 ? simple : []), ...limitText({ ...g, policies: on })]
    : []
  const scoped = on.filter((p) => !p.all_kids).flatMap((p) => p.kid_ids)
  const scopeKids = kids.filter((k) => scoped.includes(k.id))
  return (
    <Link to={`/rules/${g.id}`} className="row group-row" style={{ "--c": g.color } as React.CSSProperties}>
      <span className="group-swatch" />
      <span className="grow">
        <span className="title">{g.name}</span>
        <span className="sub">
          {on.length === 0 ? (
            <span className="off-word">Off</span>
          ) : (
            <>
              {limits.map((l, i) => (
                <span key={i} className={`limit-chip ${l.a}`} data-testid="rule-chip">
                  <ActionIcon action={l.a} size={11} />
                  {l.t}
                </span>
              ))}
              {scopeKids.map((k) => (
                <span
                  key={k.id}
                  className="dot"
                  style={{ "--c": k.color } as React.CSSProperties}
                  title={k.name}
                />
              ))}
            </>
          )}
        </span>
      </span>
      {simple.length > 2 && <WeekGlyph schedule={schedule} />}
      <ChevronRight size={18} className="faint" />
    </Link>
  )
}

function Defaults() {
  const s = useSettings()
  const m = useSettingsMutation()
  if (!s.data) return null
  const opts = ACTIONS.map((a) => ({
    value: a,
    label: (
      <span className={`seg-act ${a}`}>
        <ActionIcon action={a} size={13} />
        {ACTION_LABEL[a]}
      </span>
    ),
  }))
  return (
    <section className="section">
      <h2>Everything else</h2>
      <div className="list">
        <div className="row defaults-row">
          <span className="grow title">Apps</span>
          <Segmented
            label="Apps"
            value={s.data.default_app_action}
            options={opts}
            onChange={(v) => m.mutate({ default_app_action: v })}
          />
        </div>
        <div className="row defaults-row">
          <span className="grow title">Websites</span>
          <Segmented
            label="Websites"
            value={s.data.default_web_action}
            options={opts}
            onChange={(v) => m.mutate({ default_web_action: v })}
          />
        </div>
      </div>
    </section>
  )
}

function Preview({ kids, groups }: { kids: Kid[]; groups: Group[] }) {
  const [kidId, setKidId] = useState<string | null>(null)
  const kid = kidId ?? kids[0]?.id
  const [kind, setKind] = useState<"web" | "app">("web")
  const [text, setText] = useState("")
  const apps = groups.flatMap((g) =>
    g.matchers.filter((m) => (m.kind === "app" && !m.value.endsWith("*")) || m.kind === "process"),
  )
  const run = useMutation({
    mutationFn: async () => {
      const subject = parseTarget(
        kind === "app" ? (apps.find((a) => a.label === text)?.value ?? text) : text,
        kind,
      )
      if (!subject || !kid) throw new Error(kind === "web" ? "Type a website address." : "Type an app.")
      return data(
        api.POST("/api/kids/{kid_id}/preview", { params: { path: { kid_id: kid } }, body: { subject } }),
      )
    },
  })
  return (
    <section className="preview" aria-label="Check a decision">
      <form
        className="preview-form"
        onSubmit={(e) => {
          e.preventDefault()
          run.mutate()
        }}
      >
        <div className="preview-top">
          {kids.length > 1 && (
            <div className="chips">
              {kids.map((k) => (
                <button
                  key={k.id}
                  type="button"
                  className="chip sm"
                  aria-pressed={k.id === kid}
                  onClick={() => {
                    setKidId(k.id)
                    run.reset()
                  }}
                >
                  <span className="dot" style={{ "--c": k.color } as React.CSSProperties} />
                  {k.name}
                </button>
              ))}
            </div>
          )}
          <Segmented
            label="Kind"
            value={kind}
            onChange={(v) => {
              setKind(v)
              setText("")
              run.reset()
            }}
            options={[
              { value: "web", label: "Website" },
              { value: "app", label: "App" },
            ]}
          />
        </div>
        <div className="preview-input">
          <div className="search">
            <Search size={18} />
            <input
              className="input"
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={kind === "web" ? "youtube.com" : "Minecraft"}
              aria-label={kind === "web" ? "Website" : "App"}
              list={kind === "app" ? "known-apps" : undefined}
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              inputMode={kind === "web" ? "url" : "text"}
            />
            <button className="btn primary sm" disabled={!text.trim() || run.isPending}>
              {run.isPending ? "…" : "Check"}
            </button>
          </div>
          <datalist id="known-apps">
            {apps.map((a) => (
              <option key={a.id} value={a.label ?? a.value} />
            ))}
          </datalist>
        </div>
      </form>
      {run.error && <p className="error-line">{run.error.message}</p>}
      {run.data && (
        <Explain
          decision={run.data.decision}
          source={run.data.source}
          reason={run.data.reason}
          note={run.data.parent_note}
          trace={run.data.trace as Trace}
          groups={groups}
          pending={run.data.llm_pending}
        />
      )}
    </section>
  )
}

const GROUP_COLORS = [
  "#ff6b6b",
  "#f59f00",
  "#fab005",
  "#40c057",
  "#12b886",
  "#22b8cf",
  "#4dabf7",
  "#7950f2",
  "#be4bdb",
  "#e64980",
  "#868e96",
]

function NewGroup({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [name, setName] = useState("")
  const qc = useQueryClient()
  const nav = useNavigate()
  const toast = useToast()
  return (
    <Sheet open={open} onClose={onClose} title="New group">
      <form
        className="form"
        onSubmit={async (e) => {
          e.preventDefault()
          try {
            const color = GROUP_COLORS[Math.floor(Math.random() * GROUP_COLORS.length)]!
            const g = await data(api.POST("/api/groups", { body: { name: name.trim(), color } }))
            void qc.invalidateQueries({ queryKey: keys.groups })
            setName("")
            onClose()
            nav(`/rules/${g.id}`)
          } catch (err) {
            toast({ text: (err as Error).message, tone: "error" })
          }
        }}
      >
        <div className="field">
          <label htmlFor="g-name">Name</label>
          <input
            id="g-name"
            className="input big"
            value={name}
            onChange={(e) => setName(e.target.value)}
            autoFocus
          />
        </div>
        <button className="btn primary big" disabled={!name.trim()}>
          Create
        </button>
      </form>
    </Sheet>
  )
}

export { GROUP_COLORS }
