---
name: public-site
description: Update and deploy the public website (guardian.opendle.com) and its self-hosting guide. Use after a change to docs/guide/, docs/privacy.md or site/, or when a screen shown on the home page changes.
---

# Public site

1. Guide text: edit `docs/guide/<page>.md` (rules in `site/AGENTS.md` > The guide). New page: add it to `params.guide` in `site/hugo.toml`.
2. Screens changed: `make -C site screenshots`.
3. Look at it: `make -C site dev`, open http://127.0.0.1:1313 (light, dark, 390 px wide).
4. `make -C site lint test`.
5. Commit with `scripts/commit "..." site docs/guide docs/privacy.md` (only the paths you changed).
6. `make -C site deploy`. It ends with `guardian.opendle.com runs <commit>`.
