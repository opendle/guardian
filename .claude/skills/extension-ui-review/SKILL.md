---
name: extension-ui-review
description: Review and refine the kid-facing Chrome extension UI (in-page overlay, block page) with real screenshots in light and dark mode. Use after any change to extension/src/ui, src/content/overlay.ts or src/pages/blocked.ts.
---

# Extension UI review

1. `make -C extension screenshots`. It builds, runs Chromium with a temp profile and a fake Mac app, and writes PNGs to `extension/out/screenshots/` (challenge, challenge-mobile, pending, offline, block, block-compose, block-waiting, block-denied; each `-light` and `-dark`).
2. Open every PNG and check:
   - One glance: heading, subject, one action stands out. No helper text, no taglines.
   - Body text uses the system font (not a serif fallback); headings use the rounded font.
   - Contrast in both schemes; the page behind the overlay is not readable.
   - No layout jump between block page states.
3. Change tokens in `extension/src/ui/theme.ts` first; component CSS stays in `overlay.ts` / `blocked.ts`.
4. Repeat until it is right, then `make -C extension lint test e2e` and commit.
