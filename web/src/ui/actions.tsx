import { Ban, Check, Hand, Sparkles } from "lucide-react"
import type { Action } from "../api/types"

export const ACTIONS: Action[] = ["allow", "challenge", "llm", "block"]

export const ACTION_LABEL: Record<Action, string> = {
  allow: "Allow",
  challenge: "Challenge",
  llm: "AI decides",
  block: "Block",
}

export const DECISION_PAST: Record<Action, string> = {
  allow: "Allowed",
  challenge: "Challenged",
  llm: "AI",
  block: "Blocked",
}

export const SOURCE_LABEL: Record<string, string> = {
  rule: "rule",
  llm: "AI",
  default: "default",
  grant: "approved",
}

export function ActionIcon({ action, size = 16 }: { action: Action; size?: number }) {
  const p = { size, strokeWidth: 2.4, "aria-hidden": true }
  if (action === "allow") return <Check {...p} />
  if (action === "challenge") return <Hand {...p} />
  if (action === "llm") return <Sparkles {...p} />
  return <Ban {...p} />
}

/** Colored pill: icon + word. */
export function ActionPill({ action, label, big }: { action: Action; label?: string; big?: boolean }) {
  return (
    <span className={`apill ${action}${big ? " big" : ""}`}>
      <ActionIcon action={action} size={big ? 18 : 14} />
      {label ?? ACTION_LABEL[action]}
    </span>
  )
}
