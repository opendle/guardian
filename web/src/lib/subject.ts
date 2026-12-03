import type { MatcherKind, Subject, SubjectIn } from "../api/types"

export function isYouTubeVideo(s: Subject): boolean {
  return !!s.youtube && (s.youtube.page === "watch" || s.youtube.page === "shorts" || !!s.youtube.video_id)
}

/** Main line: video title, page title, or app name. */
export function subjectTitle(s: Subject): string {
  if (s.kind === "app") return s.app_name || s.label
  const t = (s.title ?? "").replace(/ - YouTube$/, "").trim()
  return t || s.host?.replace(/^www\./, "") || s.label
}

/** Second line: YouTube channel or host for pages; nothing for apps. */
export function subjectWhere(s: Subject): string | null {
  if (s.kind === "app") return null
  if (s.youtube?.channel_name) return s.youtube.channel_name
  const host = s.host?.replace(/^www\./, "") ?? null
  return host && host !== subjectTitle(s) ? host : null
}

export function faviconUrl(s: Pick<Subject, "kind" | "host" | "url">): string | null {
  if (s.kind !== "web" || !s.host || !s.url?.startsWith("http")) return null
  return `${new URL(s.url).origin}/favicon.ico`
}

export function hostFavicon(host: string): string {
  return `https://${host}/favicon.ico`
}

/** Monogram for apps and pages without an icon. */
export function monogram(name: string): string {
  const clean = name.replace(/^www\./, "").replace(/^(com|org|io|net|app)\./, "")
  const ch = [...clean].find((c) => /[\p{L}\p{N}]/u.test(c))
  return (ch ?? "?").toUpperCase()
}

/** Typed target in the decision preview: a URL/domain, or a bundle ID. */
export function parseTarget(raw: string, kind: "app" | "web"): SubjectIn | null {
  const v = raw.trim()
  if (!v) return null
  if (kind === "app") return { kind: "app", bundle_id: v, app_name: v }
  let url = v
  if (!/^[a-z][a-z0-9+.-]*:/i.test(url)) url = "https://" + url
  try {
    const u = new URL(url)
    if (!u.hostname.includes(".") && u.protocol.startsWith("http")) return null
    u.hash = ""
    const out = u.toString()
    return { kind: "web", url: out, title: u.hostname }
  } catch {
    return null
  }
}

/** Kind of matcher a free-text value most likely is. */
export function guessMatcherKind(v: string): MatcherKind {
  const s = v.trim()
  if (/^https?:\/\//i.test(s)) return s.includes("*") ? "url_pattern" : "url_prefix"
  if (/^UC[\w-]{22}$/.test(s)) return "youtube_channel"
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
  { kind: "browser", label: "Any browser" },
]
