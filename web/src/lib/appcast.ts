export interface Release {
  version: string
  build: number
  url: string
  date: string | null
}

const SPARKLE = "http://www.andymatuschak.org/xml-namespaces/sparkle"

/** Latest release in a Sparkle appcast (highest build number). Relative URLs resolve against `base`. */
export function latestRelease(xml: string, base?: string): Release | null {
  const doc = new DOMParser().parseFromString(xml, "application/xml")
  let best: Release | null = null
  for (const item of Array.from(doc.getElementsByTagName("item"))) {
    const enc = item.getElementsByTagName("enclosure")[0]
    const url = enc?.getAttribute("url")
    if (!enc || !url) continue
    const text = (name: string) =>
      item.getElementsByTagNameNS(SPARKLE, name)[0]?.textContent ?? enc.getAttributeNS(SPARKLE, name) ?? null
    const build = Number(text("version") ?? 0)
    const version = text("shortVersionString") ?? String(build)
    const date = item.getElementsByTagName("pubDate")[0]?.textContent ?? null
    if (!best || build > best.build) best = { version, build, url, date }
  }
  return (
    best && {
      version: best.version,
      build: best.build,
      url: base ? new URL(best.url, base).href : best.url,
      date: best.date,
    }
  )
}

export function formatRelease(r: Pick<Release, "version" | "build">): string {
  return r.build > 0 && r.version !== String(r.build) ? `${r.version} (${r.build})` : r.version
}

function parseVersion(raw: string): { parts: number[]; build: number | null } | null {
  const m = raw.trim().match(/^(\d+(?:\.\d+)*)(?:\s*\((\d+)\))?$/)
  if (!m) return null
  return {
    parts: m[1]!.split(".").map(Number),
    build: m[2] !== undefined ? Number(m[2]) : null,
  }
}

/** True when a paired device runs an older Mac app version or build than the latest appcast release. */
export function isOutdated(
  clientVersion: string | null | undefined,
  latest: Pick<Release, "version" | "build"> | null | undefined,
): boolean {
  if (!clientVersion || !latest) return false
  const cur = parseVersion(clientVersion)
  const target = parseVersion(latest.version)
  if (!cur || !target) return false
  const len = Math.max(cur.parts.length, target.parts.length)
  for (let i = 0; i < len; i++) {
    const a = cur.parts[i] ?? 0
    const b = target.parts[i] ?? 0
    if (a !== b) return a < b
  }
  if (cur.build !== null && latest.build > 0) return cur.build < latest.build
  return false
}
