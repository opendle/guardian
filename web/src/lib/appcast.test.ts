// @vitest-environment jsdom
import { expect, it } from "vitest"
import { latestRelease } from "./appcast"

it("picks the highest build", () => {
  const xml = `<?xml version="1.0"?><rss xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle"><channel>
  <item><title>1.0</title><sparkle:version>10</sparkle:version><sparkle:shortVersionString>1.0</sparkle:shortVersionString>
  <enclosure url="https://h/updates/macos/A-10.zip" length="1" type="application/octet-stream"/></item>
  <item><title>1.1</title><pubDate>Wed, 02 Dec 2026 10:00:00 +0000</pubDate>
  <enclosure url="https://h/updates/macos/A-12.zip" sparkle:version="12" sparkle:shortVersionString="1.1" length="1"/></item>
  </channel></rss>`
  expect(latestRelease(xml)).toEqual({
    version: "1.1",
    url: "https://h/updates/macos/A-12.zip",
    date: "Wed, 02 Dec 2026 10:00:00 +0000",
  })
  expect(latestRelease("<rss><channel></channel></rss>")).toBeNull()
  const rel = `<rss><channel><item><enclosure url="A-3.zip"/></item></channel></rss>`
  expect(latestRelease(rel, "https://h/updates/macos/appcast.xml")?.url).toBe(
    "https://h/updates/macos/A-3.zip",
  )
})
