import { Inbox, Laptop, MessageCircleQuestion, Sparkles, Volume2 } from "lucide-react"
import type { Action, TimelineEntry } from "../api/types"
import { clock, dur, durShort, minutesLabel } from "../lib/format"
import { subjectTitle, subjectWhere } from "../lib/subject"
import { ActionIcon, DECISION_PAST, SOURCE_LABEL } from "./actions"
import { SubjectIcon } from "./SubjectIcon"

export const ALERT_TEXT: Record<string, string> = {
  quit: "App quit",
  silent: "Went silent",
  killed: "App was force-quit",
  extension_missing: "Chrome extension missing",
  unpaired: "Unpaired",
}

function grantMinutes(g: { starts_at: string; ends_at: string }): number {
  return Math.round((new Date(g.ends_at).getTime() - new Date(g.starts_at).getTime()) / 60000)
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
  compact,
  onOpen,
}: {
  e: TimelineEntry
  compact?: boolean
  onOpen?: (e: TimelineEntry) => void
}) {
  const click = onOpen ? () => onOpen(e) : undefined
  const Tag = click ? "button" : "div"
  if (e.type === "activity" || e.type === undefined) {
    const a = e as Extract<TimelineEntry, { started_at: string }>
    const where = subjectWhere(a.subject)
    const d = a.decision?.decision
    const ai = aiNote(a.decision)
    return (
      <Tag className={`entry activity${a.open ? " open" : ""}`} onClick={click}>
        <time className="t num">{clock(a.started_at)}</time>
        <SubjectIcon subject={a.subject} size={compact ? 28 : 34} />
        <span className="grow">
          <span className="title">{subjectTitle(a.subject)}</span>
          {(where || (!compact && a.subject.groups?.length)) && (
            <span className="sub">
              {where && <span className="where">{where}</span>}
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
      </Tag>
    )
  }
  if (e.type === "decision") {
    return (
      <Tag className={`entry event k-decision`} onClick={click}>
        <time className="t num">{clock(e.at)}</time>
        <span className={`eicon ${e.decision}`}>
          <ActionIcon action={e.decision as Action} size={15} />
        </span>
        <span className="grow">
          <span className="title">
            <b>{DECISION_PAST[e.decision]}</b> {subjectTitle(e.subject)}
          </span>
          {!compact && (e.reason || e.parent_note) && (
            <span className="sub wrap">{e.parent_note || e.reason}</span>
          )}
        </span>
        <span className="meta">
          {e.count > 1 && <span className="count num">×{e.count}</span>}
          <span className="src">{SOURCE_LABEL[e.source]}</span>
        </span>
      </Tag>
    )
  }
  if (e.type === "challenge") {
    const cont = e.choice === "continue"
    return (
      <Tag className="entry event k-challenge" onClick={click}>
        <time className="t num">{clock(e.at)}</time>
        <span className={`eicon ${cont ? "challenge" : "allow"}`}>
          <MessageCircleQuestion size={15} strokeWidth={2.4} />
        </span>
        <span className="grow">
          <span className="title">
            <b>{cont ? "Continued" : "Went back"}</b> {subjectTitle(e.subject)}
          </span>
          {!compact && e.reason && <span className="sub wrap">{e.reason}</span>}
        </span>
      </Tag>
    )
  }
  if (e.type === "request") {
    const st =
      e.status === "approved" && e.grant
        ? `Approved ${minutesLabel(grantMinutes(e.grant))}`
        : { pending: "Waiting", approved: "Approved", denied: "Denied", expired: "Expired" }[e.status]
    return (
      <Tag className={`entry event k-request ${e.status}`} onClick={click}>
        <time className="t num">{clock(e.at)}</time>
        <span className="eicon ereq">
          <Inbox size={15} strokeWidth={2.4} />
        </span>
        <span className="grow">
          <span className="title">
            <b>Asked</b> {subjectTitle(e.subject)}
          </span>
          {!compact && e.message && <span className="sub wrap">“{e.message}”</span>}
        </span>
        <span className={`rstatus ${e.status}`}>{st}</span>
      </Tag>
    )
  }
  return (
    <Tag className="entry event k-device" onClick={click}>
      <time className="t num">{clock(e.at)}</time>
      <span className="eicon block">
        <Laptop size={15} strokeWidth={2.4} />
      </span>
      <span className="grow">
        <span className="title">
          <b>{ALERT_TEXT[e.kind] ?? e.kind}</b> {e.device_name}
        </span>
      </span>
      {e.closed_at && <span className="meta src">until {clock(e.closed_at)}</span>}
    </Tag>
  )
}
