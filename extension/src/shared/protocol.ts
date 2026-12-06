// Extension protocol v1: docs/extension-protocol.md. Examples: contracts/extension/v1/.

export type YouTubePage = "watch" | "shorts" | "channel" | "search" | "home" | "other";

export interface WebMeta {
  site: "youtube" | null;
  lang?: string;
  og_type?: string;
  og_site_name?: string;
  page?: YouTubePage;
  video_id?: string;
  channel_id?: string;
  channel_name?: string;
  channel_handle?: string;
  duration_seconds?: number;
  is_short?: boolean;
  is_live?: boolean;
}

export interface WebSubject {
  kind: "web";
  url: string;
  title: string;
  description?: string;
  meta: WebMeta;
}

export type Verdict = "allow" | "block" | "challenge" | "pending";

export interface TabState {
  tab_id: number;
  window_id: number;
  subject: WebSubject;
  media_playing: boolean;
}

/** A tab that plays media and is not the active tab of the focused window. */
export interface MediaTab {
  tab_id: number;
  window_id: number;
  subject: WebSubject;
}

// Extension → Mac app
export type Hello = {
  type: "hello";
  id: string;
  token: string;
  protocol: 1;
  extension_version: string;
  instance_id: string;
  chrome_version: string;
};
export type Heartbeat = { type: "heartbeat"; window_focused: boolean };
export type State = { type: "state"; window_focused: boolean; tab: TabState | null; media_tabs?: MediaTab[] };
export type Check = { type: "check"; id: string; tab_id: number; subject: WebSubject };
export type ChallengeResponse = {
  type: "challenge_response";
  id: string;
  tab_id: number;
  check_id?: string;
  subject: WebSubject;
  choice: "continue" | "go_back";
};
export type AccessRequest = {
  type: "access_request";
  id: string;
  tab_id: number;
  /** UUID made once per "Ask a parent" submit, the same on each retry. */
  request_id: string;
  check_id?: string;
  subject: WebSubject;
  message?: string;
};
export type ExtToApp = Hello | Heartbeat | State | Check | ChallengeResponse | AccessRequest;

// Mac app → extension
export type HelloAck = {
  type: "hello_ack";
  reply_to: string;
  app_version: string;
  extension_version: string;
  paired: boolean;
  timing?: { pending_ui_delay_ms?: number };
};
export type Decision = {
  type: "decision";
  reply_to?: string;
  tab_id: number;
  subject_key: string;
  decision: Verdict;
  reason?: string | null;
  source?: string;
  check_id?: string | null;
  request_id?: string | null;
  request_expires_at?: string | null;
};
export type Ack = { type: "ack"; reply_to: string };
export type RequestStatus = "pending" | "approved" | "denied" | "expired";
export type AccessRequestAck = {
  type: "access_request_ack";
  reply_to: string;
  request_id: string;
  status: RequestStatus;
  expires_at: string;
};
export type RequestResolved = {
  type: "request_resolved";
  request_id: string;
  status: RequestStatus;
  grant?: unknown;
};
export type Recheck = { type: "recheck"; subject_keys?: string[]; all?: boolean };
export type Reload = { type: "reload"; extension_version: string };
export type ErrorMsg = { type: "error"; reply_to?: string; code: string; message: string };
export type AppToExt = HelloAck | Decision | Ack | AccessRequestAck | RequestResolved | Recheck | Reload | ErrorMsg;

const APP_TYPES = new Set([
  "hello_ack",
  "decision",
  "ack",
  "access_request_ack",
  "request_resolved",
  "recheck",
  "reload",
  "error",
]);

export function asAppMessage(value: unknown): AppToExt | null {
  if (value && typeof value === "object" && APP_TYPES.has((value as { type?: string }).type ?? "")) {
    return value as AppToExt;
  }
  return null;
}

export function parseAppMessage(text: string): AppToExt | null {
  try {
    return asAppMessage(JSON.parse(text));
  } catch {
    // Ignore malformed frames.
  }
  return null;
}

/** Returns true when version a is newer than b (dotted numbers). */
export function isNewerVersion(a: string, b: string): boolean {
  const pa = a.split(".").map((n) => parseInt(n, 10) || 0);
  const pb = b.split(".").map((n) => parseInt(n, 10) || 0);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const d = (pa[i] ?? 0) - (pb[i] ?? 0);
    if (d !== 0) return d > 0;
  }
  return false;
}
