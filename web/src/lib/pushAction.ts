import type { PushPayload } from "../api/types"

export type ClickPlan =
  { call: { path: string; body?: { minutes: number } }; fallback: string } | { open: string }

/** What a notification tap does: call the request endpoint (action buttons) or open the deep link. */
export function planClick(p: PushPayload, action: string): ClickPlan {
  const url = p.url || "/"
  const id = p.request_id
  if (id && action.startsWith("approve:")) {
    const minutes = Number(action.slice("approve:".length))
    if (Number.isInteger(minutes) && minutes > 0)
      return {
        call: { path: `/api/requests/${encodeURIComponent(id)}/approve`, body: { minutes } },
        fallback: url,
      }
  }
  if (id && action === "deny")
    return { call: { path: `/api/requests/${encodeURIComponent(id)}/deny` }, fallback: url }
  return { open: url }
}
