// Chrome Web Store images into out/store/: store icon (128×128, 96×96 artwork + 16 px transparent
// padding, as the store asks) and small promo tile (440×280).
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const out = join(dirname(fileURLToPath(import.meta.url)), "../out/store");
mkdirSync(out, { recursive: true });

const orb = (d) => `<div style="width:${d}px;height:${d}px;border-radius:50%;flex:none;
  background:radial-gradient(circle at 34% 28%,#f2fbff 0%,#a6dcff 22%,#4aa6f7 58%,#1c66d1 100%);
  box-shadow:inset 0 ${-d * 0.06}px ${d * 0.12}px rgba(0,0,0,.14);display:grid;place-items:center">
  <svg viewBox="0 0 24 24" width="${d * 0.5}" height="${d * 0.5}" fill="none" stroke="#fff" stroke-width="2.8"
    stroke-linecap="round"><path d="M9 6.5v11M15 6.5v11"/></svg></div>`;

const browser = await chromium.launch();
const page = await browser.newPage({ deviceScaleFactor: 1 });

await page.setViewportSize({ width: 128, height: 128 });
await page.setContent(`<html><body style="margin:0;background:transparent">
  <div style="width:128px;height:128px;display:grid;place-items:center">${orb(96)}</div></body></html>`);
await page.screenshot({ path: join(out, "icon-128.png"), omitBackground: true });

await page.setViewportSize({ width: 440, height: 280 });
await page.setContent(`<html><body style="margin:0">
  <div style="width:440px;height:280px;display:flex;align-items:center;justify-content:center;gap:20px;
    padding:0 28px;box-sizing:border-box;
    background:linear-gradient(135deg,#fdf1e6 0%,#f7d9e6 50%,#dcd6fb 100%);
    font-family:-apple-system,'SF Pro Rounded',system-ui,sans-serif;color:#18211f">
    ${orb(84)}<div style="display:flex;flex-direction:column;gap:4px">
      <span style="font-size:30px;font-weight:700;line-height:1.08;letter-spacing:-0.4px">Opendle Guardian</span>
      <span style="font-size:20px;font-weight:600;line-height:1.1;letter-spacing:-0.2px;color:#3d4957">Open Source</span>
    </div></div></body></html>`);
await page.screenshot({ path: join(out, "promo-440x280.png") });
await browser.close();
