import type { MatcherKind, Subject, SubjectIn } from "../api/types"
import { canonicalUrl } from "./canonical"

export function isYouTubeVideo(s: Subject): boolean {
  return !!s.youtube && (s.youtube.page === "watch" || s.youtube.page === "shorts" || !!s.youtube.video_id)
}

/** Main line: video title, page title, terminal command, or app name. */
export function subjectTitle(s: Subject): string {
  if (s.kind === "app") return s.process_name || s.app_name || s.label
  const t = (s.title ?? "").replace(/ - YouTube$/, "").trim()
  return t || s.host?.replace(/^www\./, "") || s.label
}

/** Second line: YouTube channel or host for pages; the terminal app for a terminal command; the open document for other apps. */
export function subjectWhere(s: Subject): string | null {
  if (s.kind === "app") {
    if (s.process) return s.app_name ?? s.bundle_id ?? null
    const doc = s.window_title?.trim()
    return doc && doc !== subjectTitle(s) ? doc : null
  }
  if (s.youtube?.channel_name) return s.youtube.channel_name
  const host = s.host?.replace(/^www\./, "") ?? null
  return host && host !== subjectTitle(s) ? host : null
}

export function httpUrl(url?: string | null): string | null {
  return url && /^https?:\/\//i.test(url) ? url : null
}

/** Target of the second line: the YouTube channel page, or the site home page. */
export function whereUrl(s: Subject): string | null {
  const url = httpUrl(s.url)
  if (s.kind !== "web" || !url) return null
  const yt = s.youtube
  if (yt?.channel_name) {
    if (yt.channel_handle) return `https://www.youtube.com/${encodeURI(yt.channel_handle)}`
    if (yt.channel_id) return `https://www.youtube.com/channel/${encodeURIComponent(yt.channel_id)}`
    return null
  }
  try {
    return new URL(url).origin + "/"
  } catch {
    return null
  }
}

export function faviconUrl(s: Pick<Subject, "kind" | "host" | "url" | "bundle_id">): string | null {
  if (s.kind === "web" && s.host && httpUrl(s.url)) return hostFavicon(s.host)
  if (s.kind === "app" && s.bundle_id) return appIconUrl(s.bundle_id)
  return null
}

export function hostFavicon(host: string): string {
  return `/api/icons/web?host=${encodeURIComponent(host)}`
}

export function appIconUrl(bundleId: string): string {
  return `/api/icons/app/${encodeURIComponent(bundleId)}`
}

/** Monogram for apps and pages without an icon. */
export function monogram(name: string): string {
  const clean = name.replace(/^www\./, "").replace(/^(com|org|io|net|app)\./, "")
  const ch = [...clean].find((c) => /[\p{L}\p{N}]/u.test(c))
  return (ch ?? "?").toUpperCase()
}

/** Typed target in the decision preview: a URL/domain, a bundle ID, or a terminal command ("claude"). */
export function parseTarget(raw: string, kind: "app" | "web"): SubjectIn | null {
  const v = raw.trim()
  if (!v) return null
  if (kind === "app") {
    if (/^[\w-]+$/.test(v))
      return { kind: "app", bundle_id: "com.apple.Terminal", app_name: "Terminal", process: v.toLowerCase() }
    return { kind: "app", bundle_id: v, app_name: v }
  }
  let url = v
  if (!/^[a-z][a-z0-9+.-]*:/i.test(url)) url = "https://" + url
  try {
    const u = new URL(url)
    if (!u.hostname.includes(".") && u.protocol.startsWith("http")) return null
    // No title: the server fetches the page details, as the extension sends them for a real visit.
    return { kind: "web", url: canonicalUrl(u.toString()) }
  } catch {
    return null
  }
}

/** Kind of matcher a free-text value most likely is. */
export function guessMatcherKind(v: string): MatcherKind {
  const s = v.trim()
  if (/^https?:\/\//i.test(s)) return s.includes("*") ? "url_pattern" : "url_prefix"
  if (/^UC[\w-]{22}$/.test(s)) return "youtube_channel"
  if (/^[a-z][\w-]*$/i.test(s)) return "process"
  if (/^(com|org|io|net|app|dev|us|de|fr|uk|co)\.[\w-]+\.[\w.*-]+$/i.test(s) && !s.includes("/")) {
    // Reverse-DNS with an uppercase letter or 3+ parts and a known prefix: a bundle ID.
    if (/[A-Z]/.test(s) || s.split(".").length >= 3) return "app"
  }
  return "domain"
}

export const MATCHER_KINDS: { kind: MatcherKind; label: string }[] = [
  { kind: "domain", label: "Website" },
  { kind: "app", label: "App" },
  { kind: "youtube_channel", label: "YouTube channel" },
  { kind: "url_prefix", label: "Page prefix" },
  { kind: "url_pattern", label: "URL pattern" },
  { kind: "process", label: "Terminal command" },
  { kind: "browser", label: "Any browser" },
]
