import type { components } from "./schema"

type S = components["schemas"]
export type Kid = S["KidOut"]
export type KidLive = S["KidLive"]
export type LiveSnapshot = S["LiveSnapshot"]
export type Device = S["DeviceOut"]
export type DeviceStatus = Device["status"]
export type Platform = Device["platform"]
export type Pairing = S["PairingOut"]
export type Subject = S["SubjectOut"]
export type SubjectIn = S["SubjectIn"]
export type RequestItem = S["RequestOut"]
export type GrantScope = S["GrantScopeOut"]
export type Group = S["GroupOut"]
export type GroupRef = S["GroupRef"]
export type Matcher = S["MatcherOut"]
export type MatcherIn = S["MatcherIn"]
export type MatcherKind = MatcherIn["kind"]
export type Policy = S["PolicyOut"]
export type PolicyIn = S["PolicyIn"]
export type ScheduleIn = S["ScheduleIn"]
export type LimitIn = S["LimitIn"]
export type Settings = S["SettingsOut"]
export type SettingsPatch = S["SettingsPatch"]
export type Preview = S["PreviewOut"]
export type Stats = S["StatsOut"]
export type Unknown = S["UnknownItem"]
export type Adult = S["AdultOut"]
export type Me = S["MeOut"]
export type ActivityEntry = S["ActivityEntry"]
export type DecisionEntry = S["DecisionEntry"]
export type ChallengeEntry = S["ChallengeEntry"]
export type RequestEntry = S["RequestEntry"]
export type DeviceEntry = S["DeviceEntry"]
export type TimelineEntry = ActivityEntry | DecisionEntry | ChallengeEntry | RequestEntry | DeviceEntry
export type Check = S["pcserver__api__activity__CheckOut"]
export type PushPayload = S["PushPayload"]
export type LiveRequestEvent = S["LiveRequestEvent"]
export type LiveDecisionEvent = S["LiveDecisionEvent"]
export type LiveAlertEvent = S["LiveAlertEvent"]
export type LiveMessageEvent = S["LiveMessageEvent"]
export type KidMessage = S["KidMessageOut"]

export type Action = "allow" | "block" | "challenge" | "llm"
export type Decision = "allow" | "block" | "challenge"

/** `trace` of a check or preview (architecture > Rules engine). */
export interface TraceAction {
  action: Action
  kind: "schedule" | "limit" | "default" | "focus" | "unlock"
  group_id: string | null
  group_name: string | null
  policy_id: string | null
  rule_id: string | null
  detail?: {
    start?: string
    end?: string
    weekdays?: number
    period?: "day" | "week" | "month"
    used_minutes?: number
    after_minutes?: number
  }
}
export type LlmReview = "allow" | "allow_notify" | "challenge" | "block_ask" | "block"
export interface Trace {
  continued_check_id?: string
  groups?: { id: string; name: string }[]
  grant?: { id: string; scope_kind: string; label: string } | null
  actions?: TraceAction[]
  usage_minutes?: Record<string, Record<string, number>>
  llm?: { status: string; decision?: Decision; review?: LlmReview; kid_reason?: string; model?: string }
}
