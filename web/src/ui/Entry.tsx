import { Inbox, Laptop, MessageCircleQuestion, Sparkles, Volume2 } from "lucide-react"
import type { KeyboardEvent } from "react"
import type { Action, ActivityEntry, Subject, TimelineEntry, RequestItem, RequestEntry } from "../api/types"
import { clock, dur, durShort, minutesLabel } from "../lib/format"
import { httpUrl, subjectTitle, subjectWhere, whereUrl } from "../lib/subject"
import { ActionIcon, DECISION_PAST, SOURCE_LABEL } from "./actions"
import { ExtLink } from "./ExtLink"
import { SubjectIcon } from "./SubjectIcon"

export const ALERT_TEXT: Record<string, string> = {
  quit: "App quit",
  silent: "Went silent",
  killed: "App was force-quit",
  extension_missing: "Extension missing",
  unpaired: "Unpaired",
}

const STATUS_WORD = { approved: "Approved", denied: "Denied", expired: "Expired", pending: "Waiting" }

export function grantText(r: RequestItem | RequestEntry) {
  if (r.subject.bundle_id === "guardian.unpair" && r.status === "approved") return "Unpaired"
  if (r.permanent_action === "allow") return "AI skipped"
  if (r.permanent_action === "block") return "Always blocked"
  if (r.status !== "approved" || !r.grant) return STATUS_WORD[r.status]
  const m = Math.round((new Date(r.grant.ends_at).getTime() - new Date(r.grant.starts_at).getTime()) / 60000)
  return `Approved ${minutesLabel(m)}`
}

/** The AI justification of an AI decision: the note for parents, else the reason shown to the kid. */
export function aiNote(d?: { source: string; reason?: string | null; parent_note?: string | null } | null) {
  return d?.source === "llm" ? d.parent_note || d.reason || null : null
}

export function entryKey(e: TimelineEntry): string {
  return `${e.type}:${e.id}`
}

/** One timeline line. `compact` drops the reason line (Live panels). */
export function Entry({
  e,
  activity,
  compact,
  onOpen,
}: {
  e: TimelineEntry
  activity?: ActivityEntry
  compact?: boolean
  onOpen?: (e: TimelineEntry) => void
}) {
  const click = onOpen ? () => onOpen(e) : undefined
  const onKeyDown = click
    ? (ev: KeyboardEvent<HTMLDivElement>) => {
        if (ev.target !== ev.currentTarget) return
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault()
          click()
        }
      }
    : undefined
  const rowProps = click ? { role: "button" as const, tabIndex: 0, onClick: click, onKeyDown } : {}
  const clickable = click ? " clickable" : ""
  const titleLink = (subject: Subject) => (
    <ExtLink href={httpUrl(subject.url)} className="url-link title-link">
      {subjectTitle(subject)}
    </ExtLink>
  )

  if (e.type === "activity" || e.type === undefined) {
    const a = e as Extract<TimelineEntry, { started_at: string }>
    const where = subjectWhere(a.subject)
    const d = a.decision?.decision
    const ai = d === "allow" ? null : aiNote(a.decision)
    return (
      <div className={`entry activity${a.open ? " open" : ""}${clickable}`} {...rowProps}>
        <time className="t num">{clock(a.started_at)}</time>
        <SubjectIcon subject={a.subject} size={compact ? 36 : 42} />
        <span className="grow">
          <span className="title">{titleLink(a.subject)}</span>
          {(where || (!compact && a.subject.groups?.length)) && (
            <span className="sub">
              {where &&
                (whereUrl(a.subject) ? (
                  <ExtLink href={whereUrl(a.subject)}>{where}</ExtLink>
                ) : (
                  <span className="where">{where}</span>
                ))}
              {!compact &&
                a.subject.groups?.map((g) => (
                  <span key={g.id} className="tag" style={{ "--c": g.color } as React.CSSProperties}>
                    {g.name}
                  </span>
                ))}
            </span>
          )}
          {!compact && ai && (
            <span className="sub wrap ai-note">
              <Sparkles size={12} aria-label="AI" />
              {ai}
            </span>
          )}
        </span>
        {d && d !== "allow" && (
          <span className={`mini ${d}`} title={DECISION_PAST[d]}>
            <ActionIcon action={d} size={12} />
          </span>
        )}
        {a.background && (
          <span className="faint" title="Background media" aria-label="Background media">
            <Volume2 size={14} />
          </span>
        )}
        <span className="dur num">{compact ? durShort(a.seconds) : dur(a.seconds)}</span>
      </div>
    )
  }
  if (e.type === "decision") {
    return (
      <div className={`entry event k-decision${clickable}`} {...rowProps}>
        <time className="t num">{clock(e.at)}</time>
        <span className={`eicon ${e.decision}`}>
          <ActionIcon action={e.decision as Action} size={16} />
        </span>
        <span className="grow">
          <span className="title">
            <b>{DECISION_PAST[e.decision]}</b> {titleLink(e.subject)}
          </span>
          {!compact && (e.reason || e.parent_note) && (
            <span className="sub wrap">{e.parent_note || e.reason}</span>
          )}
        </span>
        {activity ? (
          <span className="dur num">{dur(activity.seconds)}</span>
        ) : (
          <span className="meta">
            <span className="src">{SOURCE_LABEL[e.source]}</span>
          </span>
        )}
      </div>
    )
  }
  if (e.type === "challenge") {
    const cont = e.choice === "continue"
    return (
      <div className={`entry event k-challenge${clickable}`} {...rowProps}>
        <time className="t num">{clock(e.at)}</time>
        <span className="eicon challenge" title="Challenge" aria-label="Challenge">
          <MessageCircleQuestion size={16} strokeWidth={2.4} />
        </span>
        <span className="grow">
          <span className="title">
            <b>{cont ? "Continued" : "Went back"}</b> {titleLink(e.subject)}
          </span>
          {!compact && (e.parent_note || e.reason) && (
            <span className="sub wrap">{e.parent_note || e.reason}</span>
          )}
        </span>
        {activity ? (
          <span className="dur num">{dur(activity.seconds)}</span>
        ) : (
          !compact && <span className="meta">Challenge</span>
        )}
      </div>
    )
  }
  if (e.type === "request") {
    return (
      <div className={`entry event k-request ${e.status}${clickable}`} {...rowProps}>
        <time className="t num">{clock(e.at)}</time>
        <span className="eicon ereq">
          <Inbox size={16} strokeWidth={2.4} />
        </span>
        <span className="grow">
          <span className="title">
            <b>Asked</b> {titleLink(e.subject)}
          </span>
          {!compact && e.message && <span className="sub wrap">“{e.message}”</span>}
          {!compact && e.resolution_reason && <span className="sub wrap">{e.resolution_reason}</span>}
        </span>
        <span className={`rstatus ${e.status}`}>{grantText(e)}</span>
      </div>
    )
  }
  return (
    <div className={`entry event k-device${clickable}`} {...rowProps}>
      <time className="t num">{clock(e.at)}</time>
      <span className="eicon block">
        <Laptop size={16} strokeWidth={2.4} />
      </span>
      <span className="grow">
        <span className="title">
          <b>{ALERT_TEXT[e.kind] ?? e.kind}</b> {e.device_name}
        </span>
      </span>
      {e.closed_at && <span className="meta src">until {clock(e.closed_at)}</span>}
    </div>
  )
}
