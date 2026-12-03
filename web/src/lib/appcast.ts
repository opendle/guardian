export interface Release {
  version: string
  url: string
  date: string | null
}

const SPARKLE = "http://www.andymatuschak.org/xml-namespaces/sparkle"

/** Latest release in a Sparkle appcast (highest build number). Relative URLs resolve against `base`. */
export function latestRelease(xml: string, base?: string): Release | null {
  const doc = new DOMParser().parseFromString(xml, "application/xml")
  let best: (Release & { build: number }) | null = null
  for (const item of Array.from(doc.getElementsByTagName("item"))) {
    const enc = item.getElementsByTagName("enclosure")[0]
    const url = enc?.getAttribute("url")
    if (!enc || !url) continue
    const text = (name: string) =>
      item.getElementsByTagNameNS(SPARKLE, name)[0]?.textContent ?? enc.getAttributeNS(SPARKLE, name) ?? null
    const build = Number(text("version") ?? 0)
    const version = text("shortVersionString") ?? String(build)
    const date = item.getElementsByTagName("pubDate")[0]?.textContent ?? null
    if (!best || build > best.build) best = { version, url, date, build }
  }
  return (
    best && { version: best.version, url: base ? new URL(best.url, base).href : best.url, date: best.date }
  )
}
