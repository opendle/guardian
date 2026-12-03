---
name: web-ui-review
description: Review and refine the parent web app (PWA) UI with real screenshots of every screen, phone and desktop, light and dark. Use after any change in web/src/screens, web/src/ui or web/src/styles.
---

# Web UI review

1. `make -C web screenshots`. It builds, starts a real server with demo data on :8799, signs in with a virtual passkey, and writes `web/out/screenshots/<screen>-<phone|desktop|wide>-<light|dark>.png` (390×844, 1440×900, 1920×1080) (signin, live, requests, kid-timeline, kid-stats, kid-devices, kid-profile, kid-explain, rules, rules-preview, group, sort, settings).
2. Open every PNG and check:
   - One glance: what matters is the biggest thing. No helper text, taglines or secondary labels.
   - No horizontal overflow at 390 px; no clipped or overlapping text; tap targets ≥ 36 px.
   - Wide: the page uses the width (columns, side panels); no narrow centered column; text lines stay readable.
   - Color only for kid, group and action meaning; contrast in both schemes.
   - Numbers use the display face (`.num`); durations read "2 h 14 min".
3. Change tokens in `web/src/styles/tokens.css` first; component CSS in `components.css` / `screens.css`. Avoid generic class names (`.req`, `.device` are screen blocks): prefix modifiers.
4. Repeat until it is right, then `make -C web lint test e2e` and commit.
