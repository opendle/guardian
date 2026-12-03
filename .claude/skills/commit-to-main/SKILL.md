---
name: commit-to-main
description: Commit and push finished work to main when other agents work in the same checkout. Use at the end of every task, and for any commit in this repo.
---

# Commit to main (path-limited)

1. Run the tests and lint of your component (`make -C <component> test lint`).
2. List your changed paths: `git status --short -- <your dir> <shared files you edited>`. Include only files you changed for this task.
3. Write the message in ASD-STE100 Simplified Technical English: imperative, one line, max 72 chars, optional body. Example: `Add device pairing endpoint`.
4. Commit and push:
   ```sh
   scripts/commit "Add device pairing endpoint" server/src server/tests server/openapi.json
   ```
   The script runs `git add -- <paths>`, `git commit -m ... -- <paths>`, `git push origin main`, and retries on `index.lock`.
5. If the push fails after retries: stop. Do not rebase, reset, pull or force-push. Report it.

Never use `git add -A`, `git add .`, `git commit -a`, `git stash`, `git reset`, `git checkout -- .`, `git restore .`, `git rebase`, `git clean`. Never stage `.env` files (the pre-commit hook refuses them).
