// @vitest-environment jsdom
import { expect, it } from "vitest"
import { formatRelease, isOutdated, latestRelease } from "./appcast"

it("picks the highest build", () => {
  const xml = `<?xml version="1.0"?><rss xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle"><channel>
  <item><title>1.0</title><sparkle:version>10</sparkle:version><sparkle:shortVersionString>1.0</sparkle:shortVersionString>
  <enclosure url="https://h/updates/macos/A-10.zip" length="1" type="application/octet-stream"/></item>
  <item><title>1.1</title><pubDate>Wed, 02 Dec 2026 10:00:00 +0000</pubDate>
  <enclosure url="https://h/updates/macos/A-12.zip" sparkle:version="12" sparkle:shortVersionString="1.1" length="1"/></item>
  </channel></rss>`
  expect(latestRelease(xml)).toEqual({
    version: "1.1",
    build: 12,
    url: "https://h/updates/macos/A-12.zip",
    date: "Wed, 02 Dec 2026 10:00:00 +0000",
  })
  expect(latestRelease("<rss><channel></channel></rss>")).toBeNull()
  const rel = `<rss><channel><item><enclosure url="A-3.zip"/></item></channel></rss>`
  expect(latestRelease(rel, "https://h/updates/macos/appcast.xml")?.url).toBe(
    "https://h/updates/macos/A-3.zip",
  )
})

it("formats releases and detects outdated client versions", () => {
  expect(formatRelease({ version: "1.0.1", build: 87 })).toBe("1.0.1 (87)")
  expect(formatRelease({ version: "1.0.1", build: 0 })).toBe("1.0.1")
  expect(isOutdated("1.0.0", { version: "1.0.1", build: 87 })).toBe(true)
  expect(isOutdated("1.0.1 (86)", { version: "1.0.1", build: 87 })).toBe(true)
  expect(isOutdated("1.0.1 (87)", { version: "1.0.1", build: 87 })).toBe(false)
  expect(isOutdated("1.0.0", { version: "1.0.0", build: 86 })).toBe(false)
  expect(isOutdated("1.1.0 (90)", { version: "1.0.1", build: 87 })).toBe(false)
})
