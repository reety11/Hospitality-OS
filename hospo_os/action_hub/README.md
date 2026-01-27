# Action Hub (Telegram-first v0.2)

## Scope (v0.2)
- Telegram-first capture of operational actions from bound chats and DMs.
- Human-in-the-loop confirmation before any task becomes canonical.
- Task tracking, nudges, and digest delivery via Telegram DM as the primary operator channel.
- Evidence-first storage: every draft/task links back to source messages or files.
- Deterministic processing by default; LLM output is constrained and validated before use.

## Non-goals
- Not a general staff task app or a shift checklist/SOP system.
- No automatic task creation from LLM output without explicit human confirmation.
- No replacement of the dashboard system of record.
- No cross-channel delivery beyond Telegram for v0.2 (WhatsApp remains optional/deferred).

## Evidence & audit requirements
- Persist raw inbound payloads with stable identifiers (tenant + provider update IDs).
- Record source message IDs, thread context, and any media references for traceability.
- Store evidence files in controlled storage (e.g., GCS) and reference immutable URIs.
- Log every state change (draft -> confirmed/cancelled, task status updates) to audit trails.
- Enforce idempotency for inbound events and operator actions.

## Why + validation
Action Hub v0.2 is built to increase operator trust: deterministic, evidence-first flows with
clear auditability and explicit human confirmation. Validate baseline scaffolding and guardrails
with `./scripts/validate.sh` (lint + unit tests).
