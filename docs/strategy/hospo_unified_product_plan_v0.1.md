# Hospo Unified Product Plan v0.1

Date: 2026-03-02
Owner: Product + Engineering
Status: Draft for execution

## 1) Inputs Assessed

This plan is based on:

- Existing Hospo-OS repo and current Telegram-first implementation.
- Hospo-dash stripped snapshot:
  - `/Users/amreetkang/Downloads/hospo-dash-v2-clean-20260224-144523.zip`
- Openclaw docs index and key runtime/security/channel docs:
  - `https://docs.openclaw.ai/llms.txt`
- Openclaw concept inventory extracted from transcript analysis:
  - `/Users/amreetkang/Downloads/Telegram Desktop/TRANSCRIPTS_FULL_CONCEPT_INVENTORY.md`

## 2) Product Decision (Single Direction)

Build one product with two user surfaces and one shared core:

- Surface A: Telegram-first operations (Action Hub, Shift Report, approvals, alerts).
- Surface B: Web dashboard (analytics, trends, finance visibility, configuration).
- Shared core: tenancy, task/shift/report domain model, connector ingestion, permissions, audit.

Openclaw is used as runtime/control-plane infrastructure, not as the primary business datastore.

## 3) Current State (What We Have)

### 3.1 Hospo-OS strengths

- Strong Telegram-first orientation and Action Hub domain modules.
- Existing connector modules (Xero, Toast) and BigQuery schema artifacts.
- Existing shift-report and cadence-oriented modules.

### 3.2 Hospo-dash strengths

- Clear UX and dashboard contracts.
- Strong GCP/BigQuery architecture docs and runbooks.
- Good separation of infra, API, ingest, and analytics surfaces.

### 3.3 Openclaw strengths relevant to this product

- Multi-channel gateway and deterministic channel routing.
- Multi-agent isolation (workspace/session/account bindings).
- Cron/heartbeat/hook/webhook automation primitives.
- Security posture tooling (`security audit`, auth/pairing controls, secret refs).

## 4) Core Architecture to Converge On

## 4.1 Source of truth split (critical)

- Postgres (transactional system of record):
  - users, memberships, tasks, task events, shift reports, approvals, workflow state.
- BigQuery (analytics/marts):
  - connector-normalized historical facts and dashboard aggregates.
- GCS (raw/evidence object storage):
  - raw connector payloads, attachments, voice assets, export artifacts.

Rationale: this gives strong operational consistency plus cheap analytics scale.

## 4.2 Runtime boundaries

- Hospo app services own business rules and persistence.
- Openclaw owns channel transport, session/routing, automation scheduling hooks.
- Connectors feed canonical ingest contracts before materializing marts.

## 4.3 UX boundaries

- Telegram is command-and-action UX.
- Dashboard is analysis-and-review UX.
- No duplicated business logic across Telegram and dashboard.

## 5) Capability Consolidation Matrix

## 5.1 Keep directly

- Hospo-OS Action Hub and shift-report flow logic (after hardening against drift).
- Hospo-dash dashboard UX contract and page anatomy.
- Openclaw routing, pairing, cron/heartbeat, webhook and hook primitives.

## 5.2 Keep but adapt

- Connector implementations: enforce canonical contracts and deterministic sync behavior.
- Existing BigQuery schemas: align field names, grains, and freshness guarantees.
- Existing onboarding/config conventions: normalize tenant/site IDs and config validation.

## 5.3 Do not use as primary production mechanism

- In-memory stores for production state.
- Ambiguous task state machines without durable idempotency keys.
- Unbounded LLM-triggered side effects without review gates.

## 6) Execution Plan (Phased)

## Phase 0: Architecture freeze and contract lock (3-5 days)

Deliverables:

- Single canonical data contract (Postgres operational + BigQuery analytical).
- Message/event contract between Telegram runtime and core services.
- Connector contract per provider (auth, cursoring, idempotency, backfill semantics).
- ADR log for all non-trivial choices (runtime, storage, security, model routing).

Exit criteria:

- No unresolved ownership ambiguity between Hospo-OS, Hospo-dash, and Openclaw.
- All critical entities have one owner and one storage target.

## Phase 1: Vertical slice demo (7-12 days)

Must demonstrate end-to-end:

1. Create task in Telegram.
2. Task persists to Postgres with audit trail.
3. Task appears in Telegram To-Do and dashboard task view.
4. Task can be completed/snoozed/reassigned from Telegram.
5. Shift report voice capture:
   - record -> STT -> LLM rewrite -> user edit -> final submit.
6. Shift report persists structurally and appears in dashboard/review surface.

Exit criteria:

- Stable live demo script without manual DB patching.
- Deterministic happy path and at least one controlled failure path.

## Phase 2: Connector reliability and analytics hardening (10-15 days)

Deliverables:

- Xero connector fully validated against demo org:
  - idempotency, tracking categories, attachments policy toggle, backfill/incremental parity.
- Toast connector implementation to "testable without credentials" completeness:
  - auth scaffolding, cursor model, canonical mapping, raw + marts writes, tests/mocks.
- BigQuery marts with clear freshness + quality monitors.

Exit criteria:

- Connector runbook and replay/run-repair runbook complete.
- Quality gates for connector regressions in CI.

## Phase 3: Production readiness baseline (10-14 days)

Deliverables:

- Security hardening:
  - secrets manager, token auth, least privilege IAM, audit logging.
- Operability:
  - dashboards for errors/freshness/cost, alert routing, backup/restore drill.
- Performance:
  - API and dashboard SLO checks, query budget checks, queue/retry tuning.

Exit criteria:

- Defined production checklist passes in staging.
- Demo-ready and production-ready criteria are separately documented and met.

## 7) Parallel Workstreams (What can run concurrently)

## WS-A Platform + Security

- Openclaw gateway configuration, auth, pairing policy, hooks/webhook hardening.
- Secret lifecycle and IAM role minimization.
- Security audit integration into release checklist.

## WS-B Telegram Ops Surface

- Finalize Action Hub UX behavior and keyboard-driven workflow.
- Stabilize onboarding + invite flow + role binding.
- Finalize shift report voice workflow UX (confirm/re-record/edit/submit).

## WS-C Connectors + Data

- Xero final completion and non-happy-path test coverage.
- Toast build to mock-complete level, then credentialed validation when available.
- Canonical mapping tests + data quality checks.

## WS-D Dashboard Surface

- Adopt Hospo-dash UI contract and route structure.
- Build task/shift report review surfaces and analytics modules.
- Add operational status views (connector health, ingest lag, escalations).

## WS-E QA + Demo Ops

- Golden scenario scripts for live demos.
- Smoke/regression suite for Telegram + API + dashboard.
- Demo environment reset script and seeded tenant flow.

## 8) Openclaw Concepts to Adopt Now vs Later

## Adopt now

- Telegram-first control plane.
- Confidence-gated review loops.
- Cron + heartbeat split by job type.
- Security audit cadence and token-auth hardening.
- Dual-write telemetry patterns for debugging and recoverability.

## Adopt later

- Multi-council agent governance models.
- Broad cross-channel automation breadth before core product stability.
- Advanced memory graph expansions beyond core hospitality workflows.

## 9) Success Criteria

## Demo-ready

- A single operator can onboard, create/complete tasks, submit voice shift report, and show dashboard confirmation in one live flow.
- No manual data repair during demo.

## Production-ready baseline

- No in-memory-only critical state.
- Idempotent connector runs with replay capability.
- Security controls validated (secrets, IAM, auth, audit).
- Monitoring and on-call runbooks in place.

## 10) Immediate Next 7-Day Plan

1. Freeze contracts (entities, events, storage ownership).
2. Build one vertical slice integration test across Telegram -> Postgres -> Dashboard.
3. Lock shift-report voice UX and implement deterministic submit path.
4. Close remaining Xero validation tasks and publish connector sign-off report.
5. Complete Toast mock-complete build and test harness.
6. Produce client demo script and reset tooling.

---

This document is the execution anchor for combining Hospo-OS, Hospo-dash, and Openclaw into one coherent product path.
