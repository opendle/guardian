// Renders the app icons to public/ with Playwright Chromium. Run: node scripts/icons.mjs
import { chromium } from "@playwright/test"
import { writeFile } from "node:fs/promises"

const mark = (bg, arc, dot, scale = 1) => `
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  ${bg ? `<rect width="512" height="512" fill="${bg}"/>` : ""}
  <g transform="translate(256 270) scale(${scale}) translate(-256 -270)">
    <path d="M140 300 A116 116 0 0 1 372 300" stroke="${arc}" stroke-width="46" fill="none" stroke-linecap="round"/>
    <circle cx="256" cy="304" r="42" fill="${dot}"/>
  </g>
</svg>`

const icons = [
  ["icon-192.png", 192, mark("#17201c", "#e8eeeb", "#4fc28f")],
  ["icon-512.png", 512, mark("#17201c", "#e8eeeb", "#4fc28f")],
  ["icon-maskable-512.png", 512, mark("#17201c", "#e8eeeb", "#4fc28f", 0.8)],
  ["apple-touch-icon.png", 180, mark("#17201c", "#e8eeeb", "#4fc28f", 0.92)],
  ["badge.png", 96, mark(null, "#ffffff", "#ffffff", 1.15)],
]

const svgFavicon = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="112" fill="#17201c"/><path d="M140 300 A116 116 0 0 1 372 300" stroke="#e8eeeb" stroke-width="46" fill="none" stroke-linecap="round"/><circle cx="256" cy="304" r="42" fill="#4fc28f"/></svg>\n`

const browser = await chromium.launch()
const page = await browser.newPage()
for (const [name, size, svg] of icons) {
  await page.setViewportSize({ width: size, height: size })
  await page.setContent(
    `<html><body style="margin:0;background:transparent">${svg.replace("<svg ", `<svg width="${size}" height="${size}" `)}</body></html>`,
  )
  await page.screenshot({ path: `public/${name}`, omitBackground: true })
}
await browser.close()
await writeFile("public/favicon.svg", svgFavicon)
console.log("icons written")
