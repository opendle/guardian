// Messages inside the extension (content scripts, extension pages, service worker).
import type { PageInfo } from "../content/extract";
import type { RequestStatus, WebSubject } from "./protocol";

export type Guard =
  | { mode: "none" }
  | { mode: "pending" }
  | { mode: "offline" }
  | { mode: "challenge"; reason?: string; host: string; title: string };

/** Payload of blocked.html#<base64url JSON>. */
export interface BlockPayload {
  mode: "block" | "challenge";
  url: string;
  subject_key: string;
  reason?: string;
  check_id?: string;
  request_id?: string;
  request_expires_at?: string;
  subject: WebSubject;
  /** true when the block page replaced the history entry of the blocked page. */
  replaced: boolean;
}

// Content script / extension page → service worker
export type ToBackground =
  | { type: "page"; info: PageInfo; media_playing: boolean; visible: boolean }
  | { type: "media"; playing: boolean; visible: boolean }
  | { type: "guard?" }
  | { type: "challenge_choice"; choice: "continue" | "go_back" }
  | { type: "close_tab" }
  | { type: "access_request"; payload: BlockPayload; request_id: string; message?: string }
  | { type: "block_choice"; payload: BlockPayload; choice: "continue" | "go_back" };

export type AccessRequestResult =
  { ok: true; request_id: string; status: RequestStatus; expires_at: string } | { ok: false };

// Service worker → content script
export type ToContent =
  | { type: "guard"; guard: Guard }
  | { type: "notice"; text: string }
  | { type: "redirect"; url: string }
  | { type: "refresh" };

/** chrome.storage.session key for an access request status. */
export const requestKey = (id: string) => `req:${id}`;
