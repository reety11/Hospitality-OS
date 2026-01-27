# Hospo‑OS v0.1.6 — Build Lock (Airtight Execution Contract for Codex)
**Date:** 2026-01-27  
**Goal:** Remove interpretation room. Codex must implement exactly what this repo dictates.

---

## 1) Canonical pointer rule (no interpretation)
Codex MUST treat these pointer files as the only source of truth for “latest”:

- `prds/prd_<agent>.json` → versioned PRD spec  
- `build_plans/build_plan_<agent>.json` → versioned build plan  
- `docs/schemas/*latest.json` → schema pointer or embedded schema

If any non-pointer file contradicts a pointer target, the pointer target wins.

---

## 2) Prohibited actions (hard stop)
Codex MUST NOT:
- invent new features not explicitly in PRDs/build plans/decisions
- change thresholds in code (must be config)
- “simplify” by removing required steps (identity binding, quiet hours, idempotency, media persistence)
- modify legacy `PRDs/` folder or rely on it as canonical
- change schema pointer versions backward (no pointer regression)

If Codex believes a change is required, it must:
1) create a new versioned PRD/build plan/schema
2) append a decision + traceability row
3) update the pointer
4) add tests
…or stop and request clarification.

---

## 3) Absolute build order (must follow)
Codex MUST implement milestones in this exact sequence:

### M0 — Platform foundation (shared)
1) Config loader + deep merge (tenant_config + site_config)
2) RBAC enforcement + identity binding (invite-token; reject unknown Telegram IDs)
3) Idempotency layer (telegram_update_id / callback_query_id / email provider ids)
4) Media persistence (download Telegram media → GCS private; store gs://; signed URLs)
5) TelegramMessageBuilder (chunking + pagination; never exceed Telegram limits)
6) LLM schema validation + bounded repair loop (max attempts in config)
7) Notifier gate (quiet hours, bundling, delivery logging)

**Hard rule:** Do not implement any agent flows until M0 passes tests.

### M1 — Action Hub core loop (Telegram)
Implement Action Hub build plan stories for:
- To‑Do list (DM) + task lifecycle actions
- Inbox (Review/Alerts) tabs + Back behaviour
- bot-tag draft confirm → task
- email-to-task draft confirm → task
- reassignment request flow (routes to Review)
- candidate caps/dedupe/bundling/overflow for shift report followups
- history deep links + undo window

### M2 — Cadence shift reports (Telegram voice) → Action Hub Review
- shift report claim + DM modules + followups
- emits `shift_report.submitted`
- Action Hub consumes followups into Review items (candidates)

### M3 — Onboarding (provider + cleanroom gate)
- SuperAdmin onboarding status view
- connector health framework for Telegram/OpenTable/Toast/Xero
- cleanroom gate runner + activation

### M4 — Org Memory (evidence-only Q&A + task handoff)
- ingestion + embeddings + citations
- Create task handoff into Action Hub draft confirm

### M5 — Virtual Controller / Overhead Sentinel (read-only)
- Xero ingest + mapping + anomaly alerts → Inbox→Alerts

### M6 — Proof dashboards
- metrics pages from spec

---

## 4) Definition of Done (no wiggle room)
Codex must deliver all Golden Scenarios referenced in:
- `docs/GOLDEN_SCENARIOS_ACTION_HUB.md`
- Cadence golden scenarios file(s)
- Org memory golden scenarios file(s)

And must pass:
- schema pointer validation
- contract tests for event payloads
- idempotency replay tests
- cleanroom gate end-to-end fixture tests

---

## 5) If something is ambiguous
Codex must not guess. It must:
- implement the safest default already in decisions/config, OR
- add an Open Question to `docs/open_questions_build_blockers.md` and stop that feature until answered.

---
