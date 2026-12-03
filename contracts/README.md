# Contracts

Canonical example payloads for [device-protocol.md](../docs/device-protocol.md) and [extension-protocol.md](../docs/extension-protocol.md). Each side's tests decode these files, so a mismatch fails a test.

- `device/v1/*.json`: `{method, path, request?, response: {status, body?}}` (stream files: `{path, events: [{event, data}]}`).
- `extension/v1/*.json`: `{direction: "ext_to_app"|"app_to_ext", message}`.
- `url-canonicalization.json`: `[{in, out}]`.

Change them only together with the docs (skill `api-contract-change`).
