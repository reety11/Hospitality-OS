# Codex Task Log (Action Hub + Production Hardening)

## In Progress
- None.

## Done
- Enforced Postgres when using real Telegram/GCS to avoid in-memory production state.
- Added pinned Home Panel buttons: To-Do, Inbox, Create Task, Help.
- Implemented Create Task DM flow (prompt → draft → confirmation).
- Removed /triage and /drafts command entry points to keep two primary surfaces.
- Added Home Panel help action and audit logging for home panel actions.
- Added Telegram API retry handling for transient failures.
- Added GCP Secret Manager backend and required it for real Telegram/GCS.
- Added error handling + audit logging for shift report claim/submit failures.
- Added error handling for forecast approval + rejection comment flows.
- Added error handling for weekly review prompt + submission flows.
- Added OpenAI client wiring (gpt-5-nano) for task extraction and shift report rewrite.
- Added Cadence config schema v0.3 with shift report rewrite settings.
- Preserved raw shift report text and stored rewrite metadata for review/traceability.
