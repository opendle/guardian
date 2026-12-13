// Shared look for the in-page overlay (closed shadow root) and the extension pages.
// `scope` is ":host" in the shadow root and ":root" in extension pages.

export const FONT_FAMILY = "PC Rounded";
export const FONT_FILE = "fonts/nunito.woff2";

export function themeCss(scope: string): string {
  return `
${scope} {
  --bg: #f3f6f9;
  --bg-veil: rgba(243, 246, 249, 0.62);
  --card: rgba(255, 255, 255, 0.9);
  --card-edge: rgba(255, 255, 255, 0.7);
  --ink: #17202a;
  --ink-2: #5b6672;
  --line: rgba(23, 32, 42, 0.08);
  --accent: #075fbf;
  --accent-ink: #ffffff;
  --quiet: rgba(10, 111, 224, 0.09);
  --quiet-hover: rgba(10, 111, 224, 0.15);
  --ok: #1f9d55;
  --no: #c2410c;
  --shadow: 0 1px 2px rgba(16, 24, 40, 0.06), 0 30px 80px -24px rgba(16, 24, 40, 0.38);
  --orb: radial-gradient(circle at 34% 28%, #f2fbff 0%, #a6dcff 22%, #4aa6f7 58%, #1c66d1 100%);
  --orb-glow: rgba(42, 132, 240, 0.34);
  --orb-off: radial-gradient(circle at 34% 28%, #ffffff 0%, #d3dae2 30%, #9aa6b3 70%, #74808d 100%);
  --heading: "${FONT_FAMILY}", ui-rounded, -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif;
  --body: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", Arial, sans-serif;
  color-scheme: light dark;
}
@media (prefers-color-scheme: dark) {
  ${scope} {
    --bg: #11161d;
    --bg-veil: rgba(17, 22, 29, 0.66);
    --card: rgba(30, 37, 47, 0.92);
    --card-edge: rgba(255, 255, 255, 0.06);
    --ink: #edf2f7;
    --ink-2: #9aa5b1;
    --line: rgba(237, 242, 247, 0.09);
    --accent: #75b7ff;
    --accent-ink: #0b1c2f;
    --quiet: rgba(58, 141, 255, 0.14);
    --quiet-hover: rgba(58, 141, 255, 0.22);
    --ok: #4ade80;
    --no: #fb923c;
    --shadow: 0 1px 2px rgba(0, 0, 0, 0.3), 0 30px 90px -20px rgba(0, 0, 0, 0.7);
    --orb: radial-gradient(circle at 34% 28%, #e3f4ff 0%, #8ccfff 20%, #3a92f2 56%, #1550b0 100%);
    --orb-glow: rgba(58, 141, 255, 0.3);
    --orb-off: radial-gradient(circle at 34% 28%, #c9d1da 0%, #8d98a5 34%, #5b6672 72%, #3f4852 100%);
  }
}

${scope}[data-mode="block"] {
  --bg: #fff6f1;
  --orb: radial-gradient(circle at 34% 28%, #fff8f1 0%, #ffc59d 22%, #ef7754 58%, #b33328 100%);
  --orb-glow: rgba(235, 100, 54, 0.32);
  --accent: #ad3920;
  --quiet: rgba(174, 53, 33, 0.08);
  --quiet-hover: rgba(174, 53, 33, 0.14);
}
@media (prefers-color-scheme: dark) {
  ${scope}[data-mode="block"] {
    --bg: #1e1514;
    --accent: #ffad89;
    --accent-ink: #39170f;
    --quiet: rgba(255, 170, 128, 0.1);
    --quiet-hover: rgba(255, 170, 128, 0.18);
  }
}
.orb {
  position: relative;
  width: var(--orb-size, 76px);
  height: var(--orb-size, 76px);
  border-radius: 50%;
  background: var(--orb);
  box-shadow: 0 14px 40px -8px var(--orb-glow), inset 0 -6px 14px rgba(0, 0, 0, 0.12),
    inset 0 4px 10px rgba(255, 255, 255, 0.55);
  display: grid;
  place-items: center;
  color: #fff;
  flex: none;
  animation: pc-breathe 5.5s ease-in-out infinite;
}
.orb.off {
  background: var(--orb-off);
  box-shadow: 0 14px 40px -12px rgba(0, 0, 0, 0.3), inset 0 -6px 14px rgba(0, 0, 0, 0.12),
    inset 0 4px 10px rgba(255, 255, 255, 0.45);
  animation: none;
}
.orb svg {
  width: 46%;
  height: 46%;
  filter: drop-shadow(0 1px 2px rgba(0, 40, 100, 0.25));
}
@keyframes pc-breathe {
  0%, 100% { transform: scale(1); box-shadow: 0 14px 40px -8px var(--orb-glow), inset 0 -6px 14px rgba(0,0,0,.12), inset 0 4px 10px rgba(255,255,255,.55); }
  50% { transform: scale(1.045); box-shadow: 0 18px 54px -6px var(--orb-glow), inset 0 -6px 14px rgba(0,0,0,.12), inset 0 4px 10px rgba(255,255,255,.55); }
}

h1 {
  margin: 0;
  font-family: var(--heading);
  font-weight: 800;
  font-size: var(--h1-size, 25px);
  line-height: 1.18;
  letter-spacing: -0.01em;
  color: var(--ink);
  text-wrap: balance;
}
p { margin: 0; }

.subject {
  display: grid;
  gap: 2px;
  min-width: 0;
  max-width: 100%;
  padding: 11px 16px;
  border-radius: 14px;
  background: var(--line);
  text-align: center;
}
.subject .title {
  font-size: 14px;
  font-weight: 600;
  color: var(--ink);
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow-wrap: anywhere;
}
.subject .host {
  font-size: 12.5px;
  color: var(--ink-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.reason {
  font-size: 15px;
  line-height: 1.45;
  color: var(--ink);
  text-wrap: balance;
}
.note {
  font-size: 13px;
  line-height: 1.4;
  color: var(--ink-2);
}

.actions {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: 1fr;
  gap: 10px;
  width: 100%;
}
button {
  appearance: none;
  border: 0;
  margin: 0;
  height: 44px;
  padding: 0 18px;
  border-radius: 12px;
  font: 600 15px/1 var(--body);
  letter-spacing: -0.005em;
  cursor: pointer;
  transition: background-color 120ms ease, transform 80ms ease, box-shadow 120ms ease;
  -webkit-tap-highlight-color: transparent;
}
button:active { transform: scale(0.98); }
button:focus { outline: none; }
.kbd button:focus-visible { outline: 3px solid color-mix(in srgb, var(--accent) 45%, transparent); outline-offset: 2px; }
button.primary {
  background: var(--accent);
  color: var(--accent-ink);
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.18) inset, 0 6px 16px -6px color-mix(in srgb, var(--accent) 70%, transparent);
}
button.primary:hover { background: color-mix(in srgb, var(--accent) 88%, #000); }
button.secondary { background: var(--quiet); color: var(--accent); }
button.secondary:hover { background: var(--quiet-hover); }
button:disabled { opacity: 0.55; cursor: default; transform: none; }

.spinner {
  width: var(--spin-size, 18px);
  height: var(--spin-size, 18px);
  border-radius: 50%;
  border: 2.5px solid color-mix(in srgb, var(--accent) 22%, transparent);
  border-top-color: var(--accent);
  animation: pc-spin 0.8s linear infinite;
  flex: none;
}
@keyframes pc-spin { to { transform: rotate(360deg); } }

@media (prefers-reduced-motion: reduce) {
  .orb { animation: none; }
  .spinner { animation-duration: 1.6s; }
}
`;
}

const svg = (body: string) =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;

export const ICONS = {
  pause: svg('<path d="M9 6.5v11M15 6.5v11"/>'),
  question: svg(
    '<path d="M9.2 9.2a2.9 2.9 0 1 1 4.1 2.6c-.9.4-1.3 1-1.3 1.9v.6"/><path d="M12 17.6h.01" stroke-width="3.2"/>',
  ),
  power: svg('<path d="M12 4v7"/><path d="M7.1 7.3a7 7 0 1 0 9.8 0"/>'),
  check: svg('<path d="M6 12.5l4 4 8-9"/>'),
};
