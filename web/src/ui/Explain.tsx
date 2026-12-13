import type { Action, Decision, GroupRef, LlmReview, Trace, TraceAction } from "../api/types"
import { minutesLabel } from "../lib/format"
import { weekdaysLabel } from "../lib/schedule"
import { ActionIcon, ACTION_LABEL, DECISION_PAST } from "./actions"

const REVIEW_LABEL: Record<LlmReview, string> = {
  allow: "Allow",
  allow_notify: "Allow & notify",
  challenge: "Challenge",
  block_ask: "Block & ask",
  block: "Block",
}

const RANK: Record<Action, number> = { allow: 0, llm: 1, challenge: 2, block: 3 }
const PERIOD = { day: "Daily", week: "Weekly", month: "Monthly" }

function ruleText(a: TraceAction): string {
  const d = a.detail ?? {}
  if (a.kind === "default") return "Everything else"
  if (a.kind === "limit" && d.period)
    return `${PERIOD[d.period]} limit: ${minutesLabel(Math.round(d.used_minutes ?? 0))} of ${minutesLabel(d.after_minutes ?? 0)}`
  if (d.start && d.end) {
    const all = d.start === "00:00" && d.end === "00:00"
    const time = all ? "all day" : `${d.start}–${d.end === "00:00" ? "24:00" : d.end}`
    const days = (d.weekdays ?? 127) === 127 ? "" : `${weekdaysLabel(d.weekdays ?? 127)} `
    return days || !all ? `${days}${time}` : "All day"
  }
  return ""
}

/** Every rule that applies now, most restrictive first; the ones that set the result stand out. */
export function Explain({
  decision,
  source,
  reason,
  note,
  trace,
  groups,
  pending,
}: {
  decision: Decision
  source: string
  reason?: string | null
  note?: string | null
  trace: Trace
  groups?: GroupRef[]
  pending?: boolean
}) {
  const color = (id?: string | null) => groups?.find((g) => g.id === id)?.color ?? "var(--ink-3)"
  const actions = [...(trace.actions ?? [])].sort((a, b) => RANK[b.action] - RANK[a.action])
  const active = new Set(actions.map((a) => a.group_id))
  const quiet = (trace.groups ?? []).filter((g) => !active.has(g.id))
  const llm = trace.llm
  const explanation = trace.continued_check_id ? "Continued after a challenge" : reason
  return (
    <div className="explain">
      <div className={`verdict ${decision}`} data-testid="verdict">
        <span className="v-icon">
          <ActionIcon action={decision} size={22} />
        </span>
        <div>
          <p className="v-word">{DECISION_PAST[decision]}</p>
          {(explanation || pending) && (
            <p className="v-reason">{pending ? "Waiting for the AI" : explanation}</p>
          )}
        </div>
      </div>
      {trace.grant ? (
        <ul className="why">
          <li className="win">
            <span className="w-what">Approved: {trace.grant.label}</span>
            <span className="w-act allow">
              <ActionIcon action="allow" size={13} /> Allow
            </span>
          </li>
        </ul>
      ) : (
        <ul className="why">
          {actions.map((a, i) => {
            const win = a.action === "llm" ? source === "llm" : a.action === decision && source !== "llm"
            return (
              <li key={i} className={win ? "win" : "lost"}>
                <span className="w-group">
                  <span className="dot" style={{ "--c": color(a.group_id) } as React.CSSProperties} />
                  {a.kind === "focus"
                    ? "Temporary block"
                    : a.kind === "unlock"
                      ? "Full unlock"
                      : (a.group_name ?? "No group")}
                </span>
                <span className="w-what">{ruleText(a)}</span>
                <span className={`w-act ${a.action}`}>
                  <ActionIcon action={a.action} size={13} />
                  {a.action === "llm" && (llm?.review || llm?.decision)
                    ? `AI: ${REVIEW_LABEL[llm.review ?? llm.decision!]}`
                    : ACTION_LABEL[a.action]}
                </span>
              </li>
            )
          })}
          {quiet.map((g) => (
            <li key={g.id} className="none">
              <span className="w-group">
                <span className="dot" style={{ "--c": color(g.id) } as React.CSSProperties} />
                {g.name}
              </span>
              <span className="w-what">No rule now</span>
            </li>
          ))}
        </ul>
      )}
      {note && note !== reason && <p className="v-note">{note}</p>}
    </div>
  )
}
