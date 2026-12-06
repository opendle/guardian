import { useQueries, useQueryClient } from "@tanstack/react-query"
import {
  Bell,
  Check,
  CirclePlay,
  FolderPlus,
  Globe,
  Inbox,
  ShieldBan,
  Sparkles,
  Unlink,
  X,
} from "lucide-react"
import { useEffect, useState } from "react"
import { Link, useParams } from "react-router"
import { api, data } from "../api/client"
import { keys, useGroups, useKids, useRequests } from "../api/queries"
import type { ChallengeEntry, GrantScope, Kid, MatcherIn, RequestItem } from "../api/types"
import { ago, localDate, minutesLabel, until, getZone } from "../lib/format"
import { useNow } from "../lib/live"
import { enablePush, pushState, type PushState } from "../lib/push"
import { httpUrl, isYouTubeVideo, subjectTitle, subjectWhere } from "../lib/subject"
import { Empty } from "../ui/controls"
import { GroupPicker } from "../ui/GroupPicker"
import { KidAvatar } from "../ui/Kid"
import { Sheet } from "../ui/Sheet"
import { SubjectIcon } from "../ui/SubjectIcon"
import { useToast } from "../ui/Toast"

const DURATIONS = [15, 30, 60, 120]

/** Minutes from now to local midnight in the display zone. */
export function minutesToMidnight(now = new Date(), tz = getZone()): number {
  const p = new Intl.DateTimeFormat("en-GB", {
    timeZone: tz,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  })
    .formatToParts(now)
    .reduce<Record<string, string>>((o, x) => ((o[x.type] = x.value), o), {})
  return Math.max(1, 24 * 60 - (Number(p.hour) * 60 + Number(p.minute)))
}

export function RequestsPage() {
  const { id } = useParams()
  const qc = useQueryClient()
  const pending = useRequests("pending")
  const all = useRequests("all")
  const kids = useKids()
  useEffect(() => {
    if (id) void qc.invalidateQueries({ queryKey: ["requests"] })
  }, [id, qc])
  const focus = id ? all.data?.find((r) => r.id === id && r.status !== "pending") : undefined
  const history = all.data?.filter((r) => r.status !== "pending").slice(0, 15) ?? []

  return (
    <>
      <header className="page-head">
        <h1>Requests</h1>
        <PushButton />
      </header>

      {focus && (
        <div className="section">
          <ResolvedCard r={focus} />
        </div>
      )}

      <div className="section">
        {pending.isPending ? (
          <div className="skeleton" style={{ height: 220 }} />
        ) : pending.data?.length ? (
          <div className="req-list">
            {pending.data.map((r) => (
              <RequestCard key={r.id} r={r} focused={r.id === id} />
            ))}
          </div>
        ) : (
          <Empty icon={<Inbox size={40} />} title="No requests waiting" />
        )}
      </div>

      <Continues kids={kids.data ?? []} />

      {history.length > 0 && (
        <section className="section">
          <h2>Earlier</h2>
          <div className="list">
            {history.map((r) => (
              <HistoryRow key={r.id} r={r} />
            ))}
          </div>
        </section>
      )}
    </>
  )
}

function PushButton() {
  const [st, setSt] = useState<PushState | null>(null)
  useEffect(() => {
    void pushState().then(setSt)
  }, [])
  if (st !== "off") return null
  return (
    <button className="btn sm" onClick={async () => setSt(await enablePush().catch(() => "off" as const))}>
      <Bell size={16} /> Notify me
    </button>
  )
}

function matcherForScope(o: GrantScope, r: RequestItem): MatcherIn | null {
  if (o.kind === "app") return { kind: "app", value: o.value, label: o.label }
  if (o.kind === "domain") return { kind: "domain", value: o.value }
  if (o.kind === "youtube_channel") return { kind: "youtube_channel", value: o.value, label: o.label }
  if (o.kind === "subject") {
    const s = r.subject
    if (s.kind === "app" && s.process)
      return { kind: "process", value: s.process, label: s.process_name ?? s.process }
    if (s.kind === "app" && s.bundle_id)
      return { kind: "app", value: s.bundle_id, label: s.app_name ?? s.bundle_id }
    if (s.kind === "web" && s.url) return { kind: "url_prefix", value: s.url, label: subjectTitle(s) }
  }
  return null
}

function RequestCard({ r, focused }: { r: RequestItem; focused: boolean }) {
  const qc = useQueryClient()
  const toast = useToast()
  const now = useNow(15_000)
  const kids = useKids()
  const [scope, setScope] = useState(r.default_scope.kind + ":" + r.default_scope.value)
  const [reason, setReason] = useState("")
  const [memAll, setMemAll] = useState(true)
  const [memKids, setMemKids] = useState<string[]>([])
  const [grouping, setGrouping] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const isUnpair = r.subject.bundle_id === "guardian.unpair"
  const isUnlock = r.subject.bundle_id === "guardian.unlock"
  const isSystem = isUnpair || isUnlock
  const where = isSystem ? r.device_name : subjectWhere(r.subject)
  const kid = { name: r.kid_name, color: "" }
  const kidColor = kids.data?.find((k) => k.id === r.kid_id)?.color
  if (kidColor) kid.color = kidColor

  const opt = r.scope_options.find((o) => o.kind + ":" + o.value === scope) ?? r.default_scope
  const matcher =
    matcherForScope(opt, r) ??
    r.scope_options.map((o) => matcherForScope(o, r)).find((m): m is MatcherIn => m !== null) ??
    null
  const canPermanent = !isSystem && opt.kind !== "group"

  const memoryBody = () => ({
    reason: reason.trim() || null,
    remember_all_kids: memAll,
    remember_kid_ids: memAll ? null : memKids,
  })

  const toggleMemKid = (kidId: string) => {
    const next = memAll
      ? [kidId]
      : memKids.includes(kidId)
        ? memKids.filter((id) => id !== kidId)
        : [...memKids, kidId]
    setMemAll(false)
    setMemKids(next)
  }

  const done = (out: RequestItem, text: string) => {
    qc.setQueryData<RequestItem[]>(keys.requests("pending"), (xs) => xs?.filter((x) => x.id !== out.id))
    void qc.invalidateQueries({ queryKey: ["requests"] })
    void qc.invalidateQueries({ queryKey: keys.groups })
    void qc.invalidateQueries({ queryKey: keys.settings })
    void qc.invalidateQueries({ queryKey: keys.kids })
    toast({ text, tone: "ok" })
  }
  const approve = async (minutes: number) => {
    setBusy("a" + minutes)
    try {
      const out = await data(
        api.POST("/api/requests/{request_id}/approve", {
          params: { path: { request_id: r.id } },
          body: { minutes, scope: { kind: opt.kind, value: opt.value }, ...memoryBody() },
        }),
      )
      done(out, `${r.kid_name}: ${opt.label} allowed for ${minutesLabel(minutes)}`)
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
      setBusy(null)
    }
  }
  const approveUnpair = async () => {
    setBusy("unpair")
    try {
      const out = await data(
        api.POST("/api/requests/{request_id}/approve", {
          params: { path: { request_id: r.id } },
          body: { scope: { kind: opt.kind, value: opt.value }, reason: reason.trim() || null },
        }),
      )
      void qc.invalidateQueries({ queryKey: ["devices"] })
      done(out, `${r.device_name} unpaired`)
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
      setBusy(null)
    }
  }
  const alwaysAllow = async () => {
    setBusy("always-allow")
    try {
      const out = await data(
        api.POST("/api/requests/{request_id}/approve", {
          params: { path: { request_id: r.id } },
          body: { always: true, scope: { kind: opt.kind, value: opt.value }, ...memoryBody() },
        }),
      )
      done(out, `${opt.label} always allowed`)
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
      setBusy(null)
    }
  }
  const deny = async (always = false) => {
    setBusy(always ? "always-block" : "d")
    try {
      const out = await data(
        api.POST("/api/requests/{request_id}/deny", {
          params: { path: { request_id: r.id } },
          body: {
            always,
            scope: always ? { kind: opt.kind, value: opt.value } : null,
            ...memoryBody(),
          },
        }),
      )
      done(out, always ? `${opt.label} always blocked` : `${r.kid_name}: request denied`)
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
      setBusy(null)
    }
  }

  return (
    <article
      className={`req${focused ? " focused" : ""}`}
      style={{ "--c": kid.color } as React.CSSProperties}
      ref={(el) => {
        if (focused && el) el.scrollIntoView({ block: "center" })
      }}
      data-testid="request"
    >
      <header className="req-head">
        <KidAvatar kid={kid} size={28} />
        <b>{r.kid_name}</b>
        <span className="faint">{ago(r.created_at, now)}</span>
        <span className="req-exp faint">{until(r.expires_at, now)}</span>
      </header>
      <div className="req-subject">
        <SubjectIcon subject={r.subject} size={48} />
        <div className="grow">
          <p className="req-title">
            {!where && httpUrl(r.subject.url) ? (
              <a
                className="url-link title-link"
                href={httpUrl(r.subject.url)!}
                target="_blank"
                rel="noopener noreferrer"
              >
                {subjectTitle(r.subject)}
              </a>
            ) : (
              subjectTitle(r.subject)
            )}
          </p>
          {where && (
            <p className="muted">
              {httpUrl(r.subject.url) ? (
                <a
                  className="url-link"
                  href={httpUrl(r.subject.url)!}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {where}
                </a>
              ) : (
                where
              )}
            </p>
          )}
        </div>
      </div>
      {r.message && <blockquote className="req-msg">{r.message}</blockquote>}
      {r.scope_options.length > 1 && (
        <div className="req-scope" role="group" aria-label="Scope">
          {r.scope_options.map((o) => {
            const k = o.kind + ":" + o.value
            return (
              <button key={k} className="chip sm" aria-pressed={k === scope} onClick={() => setScope(k)}>
                <ScopeLabel o={o} r={r} />
              </button>
            )
          })}
        </div>
      )}
      <input
        className="input req-reason"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        placeholder="Reason (optional)"
        maxLength={500}
        aria-label="Reason"
        disabled={!!busy}
      />
      {!isSystem && (
        <div className="req-mem" role="group" aria-label="AI memory">
          <Sparkles size={14} className="faint" aria-hidden />
          <button
            type="button"
            className="chip sm"
            aria-pressed={memAll}
            onClick={() => {
              setMemAll(true)
              setMemKids([])
            }}
          >
            All kids
          </button>
          {(kids.data ?? []).map((k) => (
            <button
              key={k.id}
              type="button"
              className="chip sm"
              aria-pressed={!memAll && memKids.includes(k.id)}
              onClick={() => toggleMemKid(k.id)}
            >
              <span className="dot" style={{ "--c": k.color } as React.CSSProperties} />
              {k.name}
            </button>
          ))}
          <button
            type="button"
            className="chip sm"
            aria-pressed={!memAll && memKids.length === 0}
            onClick={() => {
              setMemAll(false)
              setMemKids([])
            }}
          >
            Off
          </button>
        </div>
      )}
      {isUnpair ? (
        <div className="req-unpair-actions">
          <button className="btn deny" onClick={() => deny(false)} disabled={!!busy} aria-label="Deny">
            <X size={18} strokeWidth={2.6} />
            Deny
          </button>
          <button className="btn primary" onClick={approveUnpair} disabled={!!busy}>
            <Unlink size={17} />
            Unpair
          </button>
        </div>
      ) : isUnlock ? (
        <div className="req-actions">
          <button className="btn deny" onClick={() => deny(false)} disabled={!!busy} aria-label="Deny">
            <X size={18} strokeWidth={2.6} />
            Deny
          </button>
          <div className="req-allow" role="group" aria-label="Allow for">
            {DURATIONS.map((m) => (
              <button key={m} className="btn allow" disabled={!!busy} onClick={() => approve(m)}>
                {minutesLabel(m)}
              </button>
            ))}
            <button className="btn allow" disabled={!!busy} onClick={() => approve(minutesToMidnight())}>
              Today
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="req-allow" role="group" aria-label="Allow for">
            {DURATIONS.map((m) => (
              <button key={m} className="btn allow" disabled={!!busy} onClick={() => approve(m)}>
                {minutesLabel(m)}
              </button>
            ))}
            <button className="btn allow" disabled={!!busy} onClick={() => approve(minutesToMidnight())}>
              Today
            </button>
          </div>
          <div className="req-perm">
            <button className="btn deny" onClick={() => deny(false)} disabled={!!busy} aria-label="Deny">
              <X size={17} strokeWidth={2.5} />
              Deny
            </button>
            <button className="btn deny" onClick={() => deny(true)} disabled={!!busy || !canPermanent}>
              <ShieldBan size={16} />
              Always block
            </button>
            <button className="btn allow" onClick={alwaysAllow} disabled={!!busy || !canPermanent}>
              <Check size={17} strokeWidth={2.5} />
              Always allow
            </button>
            {matcher && (
              <button className="btn req-group-btn" onClick={() => setGrouping(true)} disabled={!!busy}>
                <FolderPlus size={16} />
                Add to group
              </button>
            )}
          </div>
          {matcher && (
            <Sheet
              open={grouping}
              onClose={() => setGrouping(false)}
              title={`Add ${matcher.label ?? matcher.value}`}
            >
              <GroupPicker
                key={matcher.kind + ":" + matcher.value}
                matcher={matcher}
                onDone={() => {
                  void qc.invalidateQueries({ queryKey: ["requests"] })
                  setGrouping(false)
                }}
              />
            </Sheet>
          )}
        </>
      )}
    </article>
  )
}

/** Scope chip: "This video" for the subject itself, icons for channel, site and group. */
function ScopeLabel({ o, r }: { o: GrantScope; r: RequestItem }) {
  const groups = useGroups()
  if (o.kind === "subject" || (o.kind === "app" && r.subject.kind === "app"))
    return (
      <span className="chip-text">
        {isYouTubeVideo(r.subject) ? "This video" : r.subject.kind === "app" ? "This app" : "This page"}
      </span>
    )
  const color = o.kind === "group" ? groups.data?.find((g) => g.id === o.value)?.color : undefined
  return (
    <>
      {o.kind === "youtube_channel" && <CirclePlay size={14} />}
      {o.kind === "domain" && <Globe size={14} />}
      {o.kind === "group" && <span className="dot" style={{ "--c": color } as React.CSSProperties} />}
      <span className="chip-text">{o.label}</span>
    </>
  )
}

const STATUS_WORD = { approved: "Approved", denied: "Denied", expired: "Expired", pending: "Waiting" }

function grantText(r: RequestItem) {
  if (r.subject.bundle_id === "guardian.unpair" && r.status === "approved") return "Unpaired"
  if (r.permanent_action === "allow") return "Always allowed"
  if (r.permanent_action === "block") return "Always blocked"
  if (r.status !== "approved" || !r.grant) return STATUS_WORD[r.status]
  const m = Math.round((new Date(r.grant.ends_at).getTime() - new Date(r.grant.starts_at).getTime()) / 60000)
  return `Approved ${minutesLabel(m)}`
}

function ResolvedCard({ r }: { r: RequestItem }) {
  return (
    <div className={`req resolved ${r.status}`}>
      <div className="req-subject">
        <SubjectIcon subject={r.subject} size={48} />
        <div className="grow">
          <p className="req-title">
            {httpUrl(r.subject.url) ? (
              <a
                className="url-link title-link"
                href={httpUrl(r.subject.url)!}
                target="_blank"
                rel="noopener noreferrer"
              >
                {subjectTitle(r.subject)}
              </a>
            ) : (
              subjectTitle(r.subject)
            )}
          </p>
          <p className="muted">
            {r.kid_name}, {ago(r.created_at)}
          </p>
        </div>
        <span className={`rstatus ${r.status}`}>
          {grantText(r)}
          {r.resolved_by && ` by ${r.resolved_by}`}
        </span>
      </div>
      {r.resolution_reason && <blockquote className="req-msg">{r.resolution_reason}</blockquote>}
    </div>
  )
}

function HistoryRow({ r }: { r: RequestItem }) {
  return (
    <Link className="row" to={`/kids/${r.kid_id}`}>
      <SubjectIcon subject={r.subject} size={40} />
      <span className="grow">
        <span className="title">{subjectTitle(r.subject)}</span>
        <span className="sub">
          {r.kid_name}, {ago(r.created_at)}
          {r.resolution_reason ? ` · ${r.resolution_reason}` : ""}
        </span>
      </span>
      <span className={`rstatus ${r.status}`}>{grantText(r)}</span>
    </Link>
  )
}

function Continues({ kids }: { kids: Kid[] }) {
  const [from] = useState(() => new Date(Date.now() - 2 * 86400_000).toISOString())
  const res = useQueries({
    queries: kids.map((k) => ({
      queryKey: [...keys.challenges, k.id],
      queryFn: () =>
        data(
          api.GET("/api/kids/{kid_id}/timeline", {
            params: { path: { kid_id: k.id }, query: { from, types: "challenge", limit: 30 } },
          }),
        ),
      staleTime: 30_000,
    })),
  })
  const items = res
    .flatMap((q, i) =>
      ((q.data?.entries ?? []) as ChallengeEntry[])
        .filter((e) => e.choice === "continue")
        .map((e) => ({ e, kid: kids[i]! })),
    )
    .sort((a, b) => b.e.at.localeCompare(a.e.at))
    .slice(0, 10)
  if (!items.length) return null
  return (
    <section className="section">
      <h2>Continued after a challenge</h2>
      <div className="list">
        {items.map(({ e, kid }) => (
          <Link key={e.id} className="row" to={`/kids/${kid.id}?date=${localDate(e.at)}`}>
            <SubjectIcon subject={e.subject} size={40} />
            <span className="grow">
              <span className="title">{subjectTitle(e.subject)}</span>
              <span className="sub">{e.reason ?? subjectWhere(e.subject)}</span>
            </span>
            <span className="row-kid">
              <KidAvatar kid={kid} size={22} />
              <span className="faint num">{ago(e.at)}</span>
            </span>
          </Link>
        ))}
      </div>
    </section>
  )
}
