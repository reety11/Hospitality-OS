# Codex Execution Runbook — Hospo‑OS v0.1.6 (Telegram‑First)
**Date:** 2026‑01‑27  
**Audience:** Codex (coding agent)  
**Goal:** Implement a production‑lean v0.1 of Hospo‑OS where **Telegram is the primary interaction UI** for site teams, with a minimal mobile‑first web control plane where required.

This repo contains **contracts and plans**, not code. Implement strictly from the canonical artifacts and **do not drift**.

---

## What changed in v0.1.5 (vs v0.1.4)
### Action Hub UX streamlining (critical adoption improvement)
- **Action Hub PRD latest** → `prds/prd_action_hub.json` → `prds/prd_action_hub_v0.2.3.json`
- **Action Hub build plan latest** → `build_plans/build_plan_action_hub.json` → `build_plans/build_plan_action_hub_v0.2.3.json`
- **Action Hub config schema latest** → `docs/schemas/action_hub_config.schema.latest.json` → v0.5

Key operator-visible change:
- Telegram DM has **two primary surfaces only**:
  1) **To‑Do** (tasks assigned to the user)
  2) **Inbox** (tabs: **Review** + **Alerts**)

Review merges drafts/candidates/triage/reassign-requests into one queue.

### Contract hygiene
- Canonical notification policy for v0.1 is now explicit:
  - `docs/notifications_policy_telegram_first_v0.1.md`
- Canonical system contracts (event name errata) are explicit:
  - `docs/system_contracts_v0.1.1.md`

### Build plan pointer clean-up (drift prevention)
- **Cadence build plan latest** → `build_plans/build_plan_cadence_engine.json` → v0.1.3 (schema pointers; no hardcoded bumps)
- **Onboarding build plan latest** → `build_plans/build_plan_onboarding.json` → v0.1.3 (schema pointers; no hardcoded bumps)
- **Org Memory build plan** updated to v0.1.2 (no pointer file required)

---

## 0) Canonical rules (non‑negotiable)
1) **Update‑never‑overwrite**
   - Do **not** edit prior versioned PRDs/build plans/schemas.
   - If you must change a spec/schema: create a new versioned file and update the pointer file:
     - PRD pointer: `prds/prd_<agent>.json`
     - Build plan pointer: `build_plans/build_plan_<agent>.json`
     - Schema pointer: `docs/schemas/<schema>.latest.json`

2) **Config is canonical**
   - Any numeric threshold/limit/timer/cap lives in config schemas:
     - `docs/schemas/tenant_config.schema.latest.json`
     - `docs/schemas/site_config.schema.latest.json`
     - agent config schema pointers (e.g. `docs/schemas/action_hub_config.schema.latest.json`)
   - No hardcoded “golden rules” in code.

3) **Deterministic first**
   - State transitions and calculations are deterministic and auditable.
   - LLMs only for schema‑guarded extraction/summary, gated by config, and always logged.

4) **Humans in the loop**
   - Default: unstructured inputs become **Review items** (not tasks) until a manager/triager confirms.

5) **Telegram-first UX rule**
   - DM-first for tasks, review, alerts, reminders.
   - Group chats are capture + lightweight visibility only (no finance/HR detail).

---

## 1) “Source of truth” files to implement from
Codex must read these before writing code.

### Platform rules
- `docs/decisions_log.md`
- `docs/rbac_matrix.md`
- `docs/security_privacy.md`
- `docs/event_taxonomy.md`
- `docs/requirements_traceability.md`

### Canonical messaging + contracts for v0.1
- `docs/notifications_policy_telegram_first_v0.1.md`  ✅ (canonical)
- `docs/system_contracts_v0.1.1.md` ✅ (canonical)

### Action Hub (Telegram-first)
- PRD pointer: `prds/prd_action_hub.json` (latest)
- Build plan pointer: `build_plans/build_plan_action_hub.json` (latest)
- Working notes (UX + contracts):
  - `docs/working_notes/telegram_first_v0.1/hospo_os_action_hub_inbox_streamlining_addendum_v0_1_2026-01-27.md`
  - `docs/working_notes/telegram_first_v0.1/hospo_os_action_hub_alerts_inbox_addendum_v0_1_1_2026-01-27.md`
  - `docs/working_notes/telegram_first_v0.1/hospo_os_action_hub_workflow_contract_v0_1_2_2026-01-23.md` (+ later addendums)

### Cadence Engine
- PRD pointer: `prds/prd_cadence_engine.json`
- Build plan pointer: `build_plans/build_plan_cadence_engine.json`
- Shift report contract notes:
  - `docs/working_notes/telegram_first_v0.1/hospo_os_shift_report_workflow_contract_v0_1_2026-01-22.md`
  - `docs/working_notes/telegram_first_v0.1/hospo_os_shift_report_workflow_contract_addendum_v0_1_1_2026-01-22.md`

### Onboarding
- PRD pointer: `prds/prd_onboarding.json`
- Build plan pointer: `build_plans/build_plan_onboarding.json`
- Provider notes:
  - `docs/working_notes/telegram_first_v0.1/hospo_os_onboarding_agent_blueprint_v0_1_2026-01-26.md` (note superseded sections)

### Virtual Controller / Margin Guardian / Org Memory
- PRD pointers in `prds/`
- Build plans in `build_plans/`
- Treat Telegram-first notification routing as canonical (DM + Inbox model).

---

## 2) Telegram interaction invariants (must not drift)
- In Action Hub **DM**, do not accept free-text “chat”.  
  Free text is only allowed when the bot asks for it inside a flow.
- The bot maintains a **pinned DM Home Panel** with buttons:
  - To‑Do / Inbox / Create Task (managers) / Help
- Lists (To‑Do, Inbox→Review, Inbox→Alerts) are single **editable messages** with pagination.
- All outbound Telegram content goes through **TelegramMessageBuilder** (chunking + safe formatting).

---

## 3) Critical build-breakers to solve first
1) **Telegram message limits** → implement TelegramMessageBuilder before any feature work.
2) **Media persistence** → download Telegram media to GCS immediately; never rely on Telegram file URLs.
3) **Idempotency** → dedupe using telegram_update_id/message_id, email provider ids, and source hashes.
4) **Schema validation + repair loops** for any LLM JSON outputs.
5) **Quiet hours** central notifier gate + digest flush (avoid notification walls).

---

## 4) Implementation order (recommended)
1) Shared infrastructure: config loader + deep merge + notifier gate + TelegramMessageBuilder
2) Telegram onboarding (invite-token binding) + SuperAdmin onboarding status view
3) Action Hub: To‑Do + Inbox (Review/Alerts) + task lifecycle + audit log
4) Cadence: shift report capture (voice) + followups → Action Hub Review
5) Virtual Controller ingestion + alerts routed into Inbox→Alerts
6) Org Memory retrieval/search (optional for pilot; do not block core wedge)

---

## 5) “Done” definition (pilot-ready)
- Golden scenarios pass (see `docs/GOLDEN_SCENARIOS_ACTION_HUB.md` and PRD test plans).
- Cleanroom gate passes (fresh venv, fixtures, contract tests).
- A real pilot tenant can:
  - Bind Telegram users safely
  - Create tasks from group mentions and email forwards
  - Submit shift reports via voice
  - Receive alerts and review items without losing anything
  - See history/metrics in dashboard

---

---

## Build Lock
Codex MUST follow `docs/BUILD_LOCK_v0_1_6.md` as the airtight execution contract.
