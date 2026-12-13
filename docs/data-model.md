# Data model

SQLite via SQLAlchemy 2 + Alembic. Owner: server agent. This is the logical model; column names may differ, meaning may not.

Conventions: primary keys are UUID strings unless noted. Times are UTC (`*_at`). Local times (`HH:MM`) use `settings.timezone`. Secrets (tokens, codes) are stored as SHA-256 hashes. `JSON` = SQLite JSON text.

## People and auth

**adult**: `id`, `name`, `created_at`.

**passkey**: `id`, `adult_id`, `credential_id` (bytes, unique), `public_key` (bytes), `sign_count`, `transports` (JSON), `label` (from the user agent at creation), `created_at`, `last_used_at`.

**invite**: `id`, `token_hash` (unique), `name` (the new adult name), `created_by_adult_id?` (null = CLI), `expires_at` (24 h), `used_at?`, `adult_id?` (set when used).

**session**: `id_hash` (PK), `adult_id`, `created_at`, `expires_at`, `last_seen_at`, `user_agent`.

**push_subscription**: `id`, `adult_id`, `endpoint` (unique), `p256dh`, `auth`, `user_agent`, `created_at`, `last_success_at?`, `failure_count`.

## Kids and devices

**kid**: `id`, `name`, `birthdate` (date), `instructions` (text, to the LLM), `learned_summary` (up to eight preferences from parent comments for this kid), `focus_until?` (UTC end of the group block), `focus_group_ids` (JSON list of selected groups), `focus_suspended_grants` (JSON list of earlier grant IDs that cannot override the group block), `color` (UI accent), `created_at`. Age is computed from `birthdate`; the birthdate never goes to the LLM.

**device**: `id`, `kid_id`, `name`, `platform` (`macos|ipados`), `token_hash?` (unique), `pairing_code_hash?`, `pairing_expires_at?`, `paired_at?`, `revoked_at?`, `client_version?`, `os_version?`, `hardware_model?`, `extension_version?`, `session_id?` (current app session), `boot_time?`, `last_seen_at?`, `last_state` (JSON, last heartbeat state), `unlocked_until?` (UTC end of a full unlock), `created_at`. A new pairing code replaces the old one; pairing sets `token_hash` and clears the code.

**unlock_code**: `id`, `kid_id`, `code_hash` (6 digits, not unique over time), `minutes`, `created_by_adult_id?`, `created_at`, `expires_at` (10 min), `used_at?`, `used_device_id?`. Deleted after the retention period.

**device_event**: `id` (client UUID, PK, or server UUID for `unlocked`), `device_id`, `session_id`, `type` (`started|stopping|sleep|wake|extension_missing|extension_ok|unpair|relocked|unlocked`), `at`, `received_at`, `data` (JSON).

**alert**: `id`, `device_id`, `kind` (`quit|silent|killed|extension_missing|unpaired`), `opened_at`, `closed_at?`, `notified_at?`, `data` (JSON). At most one open alert per (device, kind).

## Rules

**group**: `id`, `name` (unique), `color`, `seed_key?` (stable key of a seeded group), `created_at`.

**matcher**: `id`, `group_id`, `kind` (`app|domain|url_prefix|url_pattern|youtube_channel|browser|process|all`), `value` (`*` for `browser`; lowercase executable name for `process`), `label?` (display name, for example the channel name). Unique (`group_id`, `kind`, `value`).

**ignored_item**: `kind`, `value` (PK together, same values as a matcher), `label?`, `ignored_at`. Hidden from the "Not in any group" list. Adding the same matcher to a group deletes the row.

**policy**: `id`, `group_id`, `all_kids` (bool), `enabled` (bool), `created_at`.

**policy_kid**: (`policy_id`, `kid_id`) PK. Used when `all_kids = false`.

**schedule_entry**: `id`, `policy_id`, `weekdays` (int bitmask, Mon = 1 … Sun = 64), `start` (`HH:MM`), `end` (`HH:MM`; `end <= start` crosses midnight; `00:00`–`00:00` = all day), `action` (`allow|block|challenge|llm`).

**usage_limit**: `id`, `policy_id`, `period` (`day|week|month`), `challenge_after_minutes?`, `block_after_minutes?` (at least one set).

**grant**: `id`, `kid_id`, `scope_kind` (`subject|app|domain|youtube_channel|group|unlock`), `scope_value` (subject key, bundle ID, domain, channel ID, group ID or device ID), `label`, `starts_at`, `ends_at`, `created_by_adult_id`, `access_request_id?`.

**settings** (single row, `id = 1`):

| Field | Default |
|---|---|
| `timezone` | `TZ` env or `UTC` |
| `global_instructions` | empty |
| `learned_summary` | empty (up to eight preferences from parent comments for all kids) |
| `default_app_action` | `allow` |
| `default_web_action` | `allow` |
| `offline_default_action` | `challenge` |
| `llm_wait_seconds` | 8 |
| `cache_minutes` | 60 (5 to 1440) |
| `silent_after_minutes` | 20 |
| `extension_missing_seconds` | 20 |
| `idle_seconds` | 120 |
| `notify_challenge_continue` | true |
| `notify_device_alerts` | true |
| `config_version` | int, +1 on any change that devices must refetch |
| `seeded_keys` | JSON list of `seed_key` values already seeded (deleted default groups stay deleted) |

## Activity

**subject**: `id`, `key` (unique, `app:<bundle_id>` or `web:<url>`), `kind`, `bundle_id?`, `app_name?`, `url?`, `host?`, `title?`, `description?`, `meta` (JSON; app subjects: `is_browser`, `process`, `process_name`), `first_seen_at`, `last_seen_at`. Updated with the latest details on each check or segment.

**segment**: `id` (client UUID, PK), `device_id`, `kid_id`, `subject_id`, `started_at`, `ended_at`, `open` (bool), `background` (bool, media not on screen: counts for limits, not for total screen time), `window_title?` (app subjects: focused window title, latest version wins), `updated_at`. Index (`kid_id`, `started_at`). Usage and history read only this table. An open segment counts up to now, at most 30 s past its `ended_at`.

**check** (decision log): `id`, `device_id`, `kid_id`, `subject_id`, `decision`, `source`, `reason?`, `parent_note?`, `ttl_seconds`, `trace` (JSON: matched groups, active rules with their actions, usage numbers, LLM cache hit), `llm_pending` (bool), `latency_ms`, `created_at`.

**llm_answer** (LLM cache): `id`, `kid_id`, `subject_key`, `instructions_hash`, `decision`, `kid_reason`, `parent_note`, `model`, `latency_ms`, `created_at`, `expires_at` (local midnight). Unique (`kid_id`, `subject_key`, `instructions_hash`).

**challenge_response**: `id` (client UUID), `check_id?`, `device_id`, `kid_id`, `subject_id`, `choice` (`continue|go_back`), `at`.

**usage_notification**: `id`, `kid_id`, `service_key`, `kind` (`llm_notice|llm_request|challenge_continue|access_request`), `created_at`. One row per usage alert queued for parents. Index (`kid_id`, `created_at`). Maintenance deletes entries after the 24-hour alert window.

**access_request**: `id` (client UUID), `kid_id`, `device_id`, `subject_id`, `check_id?`, `message?`, `status` (`pending|approved|denied|expired`), `created_at`, `expires_at`, `resolved_at?`, `resolved_by_adult_id?`, `resolution_reason?` (optional parent reason), `permanent_action?` (`allow|block`), `grant_id?`.

**kid_message**: `id`, `kid_id`, `sender_adult_id?`, `sender_name`, `body`, `created_at`, `expires_at` (24 h; extended 24 h on reply), `acknowledged_at?`, `reply_body?`, `replied_at?`, `replied_device_id?`, `dismissed_at?`. At most one active (`dismissed_at` null and unexpired) message per kid.

## Retention

Keep segments, checks and events for 400 days (year-over-year stats). Delete expired invites, sessions and pairing codes daily.
