// Renders public/icons/icon-<size>.png from the orb design. Run once after a design change:
// node scripts/icons.mjs
import { chromium } from "@playwright/test";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const out = join(dirname(fileURLToPath(import.meta.url)), "../public/icons");
const html = (size) => `<html><body style="margin:0;background:transparent">
<div style="width:${size}px;height:${size}px;display:grid;place-items:center">
  <div style="width:${size * 0.88}px;height:${size * 0.88}px;border-radius:50%;
    background:radial-gradient(circle at 34% 28%,#f2fbff 0%,#a6dcff 22%,#4aa6f7 58%,#1c66d1 100%);
    box-shadow:inset 0 ${-size * 0.06}px ${size * 0.12}px rgba(0,0,0,.14);display:grid;place-items:center">
    <svg viewBox="0 0 24 24" width="${size * 0.44}" height="${size * 0.44}" fill="none" stroke="#fff"
      stroke-width="${size <= 16 ? 3.6 : size <= 32 ? 3.2 : 2.8}" stroke-linecap="round"><path d="M9 6.5v11M15 6.5v11"/></svg>
  </div></div></body></html>`;

const browser = await chromium.launch();
const page = await browser.newPage({ deviceScaleFactor: 1 });
for (const size of [16, 32, 48, 128]) {
  await page.setViewportSize({ width: size, height: size });
  await page.setContent(html(size));
  await page.screenshot({ path: join(out, `icon-${size}.png`), omitBackground: true });
}
await browser.close();
