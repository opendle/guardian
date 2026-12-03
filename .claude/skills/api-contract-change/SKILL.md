---
name: api-contract-change
description: Change the device protocol (Mac app ⇄ server) or the extension protocol (extension ⇄ Mac app) without breaking the other agents. Use before you add, rename or remove any field, message, endpoint or behavior in docs/device-protocol.md or docs/extension-protocol.md.
---

# Contract change

Contracts: `docs/device-protocol.md` (server + mac), `docs/extension-protocol.md` (mac + extension), examples in `contracts/`.

1. Read the latest version: `git log --oneline -5 -- docs contracts`, then re-read the doc.
2. Prefer an additive change: a new optional field, a new event or message type. Receivers ignore unknown fields, so additive changes do not break anyone.
3. Breaking change (rename, remove, new required field, changed meaning): only with a real need. Before the first release, edit v1 and say "BREAKING" in the Changes line. After the first release, add `/v2` routes or `protocol: 2` and keep v1.
4. Edit, in one commit (contract files only):
   - the doc (field table, behavior);
   - the example JSON in `contracts/` (add one for a new message or endpoint);
   - a line in the doc's "Changes" section: `YYYY-MM-DD: <change> (<who must act>)`.
   ```sh
   scripts/commit "Add field X to check response" docs/device-protocol.md contracts/device/v1
   ```
5. Implement your side in your component and commit it separately.
6. In your final report, name the other component that must act.
