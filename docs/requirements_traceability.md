# Requirements Traceability (starter)

This table links **requirements → source → PRD stories → tests**. It is how we prevent feature loss when working in separate chats.

When creating an agent PRD, update rows relevant to that agent with concrete story IDs and test references.

| Req ID | Requirement | Source | Applies to | PRD stories | Tests / proof | Notes |
|---|---|---|---|---|---|---|
| REQ-001 | System is augmentation layer; does not replace POS/inventory/accounting/reservations. | system_plan.md | Platform | TBD | TBD |  |
| REQ-002 | Dataset-per-tenant in BigQuery; no per-client GCP projects. | decisions_log:D-006 | Platform | TBD | TBD |  |
| REQ-003 | Per-site RBAC with tenant-wide roles; cross-site access restricted. | decisions_log:D-005 + rbac_matrix.md | Platform | TBD | TBD |  |
| REQ-004 | WhatsApp + dashboard as primary UX; approvals in dashboard. | decisions_log:D-004 | Platform | TBD | TBD |  |
| REQ-005 | Deterministic orchestration (Pub/Sub + Workflows + Scheduler). | decisions_log:D-009 + event_taxonomy.md | Platform | TBD | TBD |  |
| REQ-006 | Deterministic-first computation; LLM for narrative/prioritisation/mapping only; no invented numbers. | decisions_log:D-008 | Platform | TBD | TBD |  |
| REQ-007 | Invoice ingestion via per-tenant address + inbound provider webhook; PDFs stored in GCS; lines in BQ. | decisions_log:D-013 | Virtual Controller | VC-* | TBD |  |
| REQ-008 | VAT position + due-date awareness + cashflow risk in Controller; standard VAT default. | decisions_log:D-014 | Virtual Controller | VC-* | TBD |  |
| REQ-009 | Allergy details fetched on-demand; avoid long-term storage. | decisions_log:D-011 | Service Sentinel + YRO | SS-* / YRO-* | TBD |  |
| REQ-010 | Margin Guardian computes AvT post-stocktake and diagnoses top drivers with investigation tree. | decisions_log:D-017 + master_feature_ledger.md | Margin Guardian | MG-* | TBD |  |
| REQ-011 | Menu engineering uses contribution margin + popularity; category-level views; optional prep labour integration. | user_decision + master_feature_ledger.md | Margin Guardian + PPP | MG-* / PPP-* | TBD |  |
| REQ-012 | YRO recommends availability/channel mix adjustments; no full automation by default. | master_feature_ledger.md | YRO | YRO-* | TBD |  |
| REQ-013 | Notification severity policy (P0/P1/P2), quiet hours, rate limits, bundling. | notifications_policy.md | Platform | TBD | TBD |  |
| REQ-014 | Audit log for recommendations + approvals + actions with evidence links. | system_contracts.md | Platform | TBD | TBD |  |
---

## Traceability updates (2026-01-12) — Virtual Controller v0.1

The table below provides **concrete story IDs and test references** for the Virtual Controller build.

| Req ID | Requirement | Applies to | PRD stories (VC) | Tests / proof | Notes |
|---|---|---|---|---|---|
| REQ-007 | Invoice ingestion via per-tenant address + inbound provider + store PDFs in GCS and extracted lines in BQ. | Virtual Controller | VC-006, VC-007, VC-009 | GS-VC-01, GS-VC-02; idempotency contract test | Includes bulk manual upload (v0.1). |
| REQ-008 | VAT position + due-date awareness + cashflow risk in controller output (default standard scheme). | Virtual Controller | VC-020, VC-021, VC-022 | GS-VC-06 | v0.1 is advisory-only; no filings/payments. |
| REQ-013 | Notification severity policy (P0/P1/P2), quiet hours, batching/digests. | Platform + Virtual Controller | VC-023, VC-024 | Contract tests: during-service rules; notification send logs | Some P1 finance items allowed during service (configurable). |
| REQ-014 | Audit log for recommendations + approvals + actions with evidence links. | Platform + Virtual Controller | VC-025, VC-024, VC-013 | Contract tests: audit log entries exist for overrides/approvals/notifications | Immutable audit log required. |
| (NEW) REQ-VC-001 | Supplier statements distinguished from invoices; statement parsed to referenced invoice list; missing invoices create GM tasks; statements never treated as spend. | Virtual Controller | VC-008, VC-010, VC-011 | GS-VC-03 | Approved decision D-025. |
| (NEW) REQ-VC-002 | GRN under-delivery discrepancies create immediate GM tasks and track credit recovery. | Virtual Controller | VC-019 | GS-VC-04 | Approved decision D-028. |
| (NEW) REQ-VC-003 | Overheads monitoring weekly variable + monthly fixed; percent-based thresholds; low-confidence alerts when invoice coverage incomplete; covers fallback to net sales. | Virtual Controller | VC-017, VC-018, VC-016 | GS-VC-05 | Approved decision D-026. |


## Traceability updates (2026-01-13) — Margin Guardian v0.1

The table below provides **concrete story IDs and golden scenario references** for the Margin Guardian v0.1 build.

| Req ID | Requirement | Applies to | PRD stories (MG) | Tests / proof | Notes |
|---|---|---|---|---|---|
| REQ-010 | Margin Guardian computes/ingests AvT post-stocktake and diagnoses causes. | Margin Guardian | MG-006, MG-017, MG-018, MG-024 | GS-MG-01 | v0.1 is inventory-led variance ingestion (MarketMan). |
| REQ-011 | Menu engineering uses contribution margin + popularity; category-level views; optional prep labour integration. | Margin Guardian + PPP | MG-019, MG-020, MG-021 | GS-MG-01 (menu section), + unit tests | Multi-window (7/28/90) with confidence gating. |
| REQ-013 | Notification severity policy (P0/P1/P2), quiet hours, during-service rules, bundling. | Platform + MG | MG-026 | Notification contract tests + GS-MG-07 | Margin P1/P2 queued during service by default. |
| REQ-014 | Audit log for recommendations + approvals + actions with evidence links. | Platform + MG | MG-028, MG-025, MG-024 | Audit log tests + GS-MG-01 | Audit entries required for mapping overrides and approvals. |
| (NEW) REQ-MG-001 | Two margin views: inventory-reported and invoice-adjusted with explicit coverage %. | Margin Guardian | MG-006B, MG-006C, MG-024 | GS-MG-01, GS-MG-02 | Invoice-adjusted view must never hide low coverage. |
| (NEW) REQ-MG-002 | Automation-first mapping with low-confidence human confirmation capped per cycle. | Margin Guardian | MG-006C, MG-003 | GS-MG-02 | Prevents operator burden and mapping drift. |
| (NEW) REQ-MG-003 | LLM summariser adds narrative value under strict schema + cost gates. | Margin Guardian | MG-029 | GS-MG-08 | Must not invent numbers; fallback to deterministic template. |
| (NEW) REQ-MG-004 | Stock count anomaly detection and recipe integrity checks are first-class variance causes. | Margin Guardian | MG-013, MG-014 | GS-MG-03/04/05/06 | High-probability root causes for variance. |
## Traceability updates (2026-01-13) — Margin Guardian v0.2 (operator calibration)

This update captures operator-calibration changes:
- Unified config model (tenant/site v0.2 schemas under `agents.<agent_id>`) — **D-037**
- Baseline-adaptive alert thresholds (no absolute £ defaults) — **D-038**
- Menu low-sales candidate surfacing — **D-039**

Impacted stories:
- MG-003 (config loader + policy)
- MG-012 (baseline computation)
- MG-019 (menu engineering)
- MG-024 (weekly pack generation)


---

## Traceability update (2026-01-13) — Margin Guardian config v0.3 calibration

- **Change:** `docs/schemas/margin_guardian_config.schema.v0.3.json` introduced (replaces absolute high-ticket £ threshold with percentile-based definition).
- **Decision linkage:** D-040, D-041, D-042.
- **Test linkage:** Menu engineering contract tests must validate:
  - high_ticket.mode behavior (percentile within category with fallback)
  - low-sales candidate output includes effective high-ticket definition used
  - config validation against `tenant_config.schema.v0.3.json` and `site_config.schema.v0.3.json`

---

## Traceability updates (2026-01-16) — Action Hub v0.1

The table below provides **concrete story IDs and golden scenario references** for the Action Hub v0.1 build.

| Req ID | Requirement | Applies to | PRD stories (AH) | Tests / proof | Notes |
|---|---|---|---|---|---|
| (NEW) REQ-AH-001 | Capture actions from WhatsApp into Tasks (explicit commands) with evidence bundles. | Action Hub | AH-004, AH-005 | GS-AH-01, GS-AH-02 | WhatsApp is primary capture source v0.1 (D-046). |
| (NEW) REQ-AH-002 | Ambient WhatsApp messages may create **Task Candidates** (triage queue) only; accept/dismiss/merge flows exist. | Action Hub | AH-005, AH-006 | GS-AH-03 | Candidate-only avoids false-positive tasks (D-046). |
| (NEW) REQ-AH-003 | Auto-routing by bucket/role with defaults; GM is primary role for single-site; escalation chain configurable. | Action Hub | AH-006, AH-007, AH-009 | Unit tests + GS-AH-04 | Routing must be explainable (deterministic reason codes). |
| (NEW) REQ-AH-004 | Due-date aware acknowledgement: ack only required when due-soon/overdue; 48h ack SLA; implicit ack via updates; no ack spam. | Action Hub | AH-007, AH-009 | GS-AH-05 | Policy is config-driven (D-047). |
| (NEW) REQ-AH-005 | Weekly digest + lightweight check-ins (WhatsApp + dashboard) with service-window gating and rate limits. | Action Hub | AH-008, AH-009 | GS-AH-06 | Weekly reminders are default (configurable). |
| (NEW) REQ-AH-006 | Continuous improvement on closure: prompt for prevent-recurrence; generate follow-up candidate/task when appropriate; repeat detection. | Action Hub | AH-010 | GS-AH-07 | Deterministic repeat signatures (bucket + keyword fingerprint). |
| (NEW) REQ-AH-007 | Dashboard-first system-of-record for tasks/candidates; no third-party task app dependency in v0.1. | Action Hub | AH-006, AH-012 | GS-AH-08 | External task app sync deferred (D-049). |
| (NEW) REQ-AH-008 | Thresholds and rules live in config schemas (tenant/site); no hardcoded golden rules in prose. | Action Hub | AH-002, AH-003 | Schema validation in CI | See D-048 and schema pointers. |


---

## Traceability updates (2026-01-26) — Action Hub v0.2 (Telegram-first)

This update captures the Telegram-first operator UX (D-050) and Action Hub v0.2 delta (D-051–D-053).

| Req ID | Requirement | Applies to | PRD stories (AH v0.2) | Tests / proof | Notes |
|---|---|---|---|---|---|
| (NEW) REQ-015 | Telegram-first operator UX (DM + group threads) with dashboard as system-of-record; WhatsApp optional. | Platform + Action Hub | AH-005, AH-006, AH-008, AH-009, AH-013 | GS-AH-09, GS-AH-10 | Decision D-050 supplements D-004 for v0.1 pilots. |
| (NEW) REQ-AH-009 | Explicit capture creates Task Card draft; human DM confirmation before task creation (default). | Action Hub | AH-007, AH-008 | GS-AH-09 | Decision D-051. |
| (NEW) REQ-AH-010 | Email-to-task (Option B first line) creates draft + confirm flow with attachments as evidence. | Action Hub | AH-010 (email part), AH-007 | GS-AH-11 | Email is opt-in only. |
| (NEW) REQ-AH-011 | Shift report Follow Ups / Actions create **candidates** only with caps + overflow and safety bypass. | Action Hub + Cadence | AH-012 | GS-AH-12 | Decision D-052. |
| (NEW) REQ-AH-012 | Attachments are supported for tasks/candidates; stored in GCS and linked in evidence bundles. | Action Hub | AH-010 | GS-AH-09, GS-AH-11 | Decision D-053. |


---

## Traceability updates (2026-01-26) — Onboarding Agent v0.1

| Req ID | Requirement | Applies to | PRD stories (ONB) | Tests / proof | Notes |
|---|---|---|---|---|---|
| (NEW) REQ-ONB-001 | Provider-led onboarding workflow with structured clarification loop and cleanroom go-live gate. | Onboarding | ONB-001, ONB-009, ONB-010, ONB-012 | Onboarding dry-run fixture; cleanroom gate report exists | Decision D-054. |
| (NEW) REQ-ONB-002 | Telegram onboarding: bind chats to sites/roles; add/invite users to correct threads; enforce RBAC for bind actions. | Onboarding + Platform | ONB-002, ONB-003 | Telegram fixture tests; audit log of bindings | Telegram-first pilots (D-050). |
| (NEW) REQ-ONB-003 | Xero onboarding: supplier canonicalisation + account/category mapping with provider-first clarifications, then client as needed. | Onboarding + Virtual Controller | ONB-006, ONB-007, ONB-008 | Mapping override tests; evidence bundles link to invoices | Supports Virtual Controller; aligns with operator notes. |
| (NEW) REQ-ONB-004 | Config-first thresholds: onboarding captures agent knobs into tenant/site config validated by schema pointers. | Onboarding + Platform | ONB-005, ONB-011 | Schema validation in CI + config merge tests | D-031. |

---

## Traceability updates (2026-01-26) — Cadence Engine v0.1

| Req ID | Requirement | Applies to | PRD stories (CE) | Tests / proof | Notes |
|---|---|---|---|---|---|
| (NEW) REQ-CE-001 | Telegram-first shift report capture (group claim + DM completion) with configurable templates and FOH/BOH split. | Cadence Engine | CE-004, CE-005, CE-006, CE-007 | Telegram E2E fixtures; idempotency tests | Decisions D-055–D-057. |
| (NEW) REQ-CE-002 | Voice input for narrative shift report modules using async STT with explicit typed fallback; enforce spend caps. | Cadence Engine | CE-008 | STT latency/cap tests; failure fallback tests | Decision D-058. |
| (NEW) REQ-CE-003 | Follow Ups / Actions section is mandatory and creates Action Hub task candidates (capped; overflow supported). | Cadence Engine + Action Hub | CE-009 | Contract test: shift_report.submitted → candidates | Decision D-052 (and integration contract). |
| (NEW) REQ-CE-004 | Weekly forecast entry UI with deterministic suggestion engine and booking pace visualisation where available. | Cadence Engine | CE-010, CE-011 | Forecast suggestion unit tests; pace model tests | Decision D-059. |
| (NEW) REQ-CE-005 | Forecast submissions are immutable versions with optional approval workflow and auditable decisions. | Cadence Engine | CE-011 | Approval transition tests + audit log assertions | Approval requirement is config-driven. |
| (NEW) REQ-CE-006 | Weekly review capture with KPI snapshot and variance commentary; follow-ups feed Action Hub candidates. | Cadence Engine | CE-012 | Weekly review fixture tests | Stored as versioned record. |
| (NEW) REQ-CE-007 | Prove-it-works metrics: completion rates, latency, and forecast accuracy surfaced in dashboard/report. | Cadence Engine | CE-013 | Metric computation tests | Used for client ROI proof. |

---

## Traceability updates (2026-01-26) — Organisational Memory v0.1

| Req ID | Requirement | Applies to | PRD stories (OM) | Tests / proof | Notes |
|---|---|---|---|---|---|
| (NEW) REQ-OM-001 | Evidence-first knowledge retrieval with citations; no hallucinations; retrieval-only fallback when LLM disabled. | Org Memory | OM-007, OM-008 | GS-OM-01, GS-OM-02, GS-OM-05 | Default is tenant-evidence only (D-061). |
| (NEW) REQ-OM-002 | Upload + ingest SOP/handbook docs into versioned raw storage and searchable index with chunking + embeddings under cost caps. | Org Memory | OM-004, OM-005, OM-006 | GS-OM-01; ingestion contract tests | Chunking/embedding thresholds are config-driven. |
| (NEW) REQ-OM-003 | RBAC + site scoping enforced before retrieval; sensitive sources (finance/HR) restricted. | Org Memory + Platform | OM-007 | GS-OM-03; RBAC contract tests | Finance docs indexing disabled by default. |
| (NEW) REQ-OM-004 | Telegram-first DM Q&A with inline buttons and audit logs for query/answer. | Org Memory | OM-008, OM-009 | Telegram E2E fixtures + idempotency tests | DM-first; avoid group spam. |
| (NEW) REQ-OM-005 | Create task from answer uses Action Hub draft + DM confirmation by default; citations attached as evidence. | Org Memory + Action Hub | OM-010 | GS-OM-01; handoff idempotency tests | Human-in-loop enforced. |
| (NEW) REQ-OM-006 | Knowledge gap loop creates candidate task to update SOPs when evidence missing or answer unhelpful. | Org Memory + Action Hub | OM-009 | GS-OM-05 | Drives continuous improvement. |
| (NEW) REQ-OM-007 | Cost control: daily caps for embeddings/answers; hard stop and graceful degradation on cap. | Org Memory | OM-006, OM-011 | Cap-stop tests + usage rollups | Logged in org_memory_usage_daily. |

## Traceability updates (2026-01-27) — Telegram-first hardening (auth, quiet hours, reliability)

This update captures platform hardening required for v0.1 pilots.

| Req ID | Requirement | Applies to | PRD stories | Tests / proof | Notes |
|---|---|---|---|---|---|
| (NEW) REQ-015 | Telegram users must be securely bound to Hospo-OS users via single-use invite tokens; non-bound users blocked from sensitive actions. | Platform + Onboarding | ONB-005, ONB-015 | Contract tests: invite claim/expiry; RBAC enforcement fixtures | Replaces self-serve role selection in v0.1. |
| (NEW) REQ-016 | Quiet hours are configurable in tenant/site config and enforced by deterministic notifier with queuing/digest. | Platform | TBD (Notifier) | Unit tests: quiet-hours queue; delivery at digest | Default bypass severities: P0 only. |
| (NEW) REQ-017 | Telegram outbound messages must not exceed platform limits; long content paginates/truncates safely. | Platform | TBD (Telegram adapter) | Fixture tests: oversize invoice summary, oversize task list | Prevents crashes/failed sends. |
| (NEW) REQ-018 | LLM outputs are schema-validated and repaired with bounded retries; failures fall back to human confirm/edit. | Platform | AH-007/008, CE-*, OM-* | Contract tests: invalid JSON repair; logs | Retry count is config-controlled. |
| (NEW) REQ-019 | Telegram media (attachments/voice notes) must be downloaded immediately to GCS; dashboard uses short-TTL signed URLs. | Platform + Cadence + Action Hub | CE-*, AH-010 | Integration tests: voice note persists; signed URL generation | Telegram links cannot be relied on. |


---

## Addendum 2026-01-27 — Traceability: Alerts Inbox history + reminders + voice caps
- D-071 → Action Hub PRD v0.2.2 → AH-018 (Undo + history links)
- D-072 → Action Hub PRD v0.2.2 → AH-019 (P1 unread reminders)
- D-073 → Action Hub PRD v0.2.2 → AH-020 (Draft TTL expiry)
- D-074 → Cadence PRD v0.1.2 → CE-014/CE-015 (Audio cap + granular editing)
- D-075 → Onboarding PRD v0.1.2 → ONB-016 (Provider SuperAdmin view)
- D-076 → Cadence↔Action Hub integration contract → dashboard deep link updates

| REQ-004A | Telegram-first (v0.1 pilots): DM Home Panel + To‑Do + Inbox (Review/Alerts); group chats for capture only. | decisions_log:D-050 + D-077 | Platform + Action Hub | AH-021 + PRD Action Hub v0.2.3 | Golden scenario GS-AH-13B | Supersedes WhatsApp-first assumption for v0.1. |

---

## Traceability updates (2026-01-30) — Onboarding Agent v0.1.2 (Telegram-first operator channel)

| Req ID | Requirement | Applies to | PRD stories (ONB) | Tests / proof | Notes |
|---|---|---|---|---|---|
| (NEW) REQ-ONB-005 | Onboarding operator workflows run via Telegram DM + dashboard; group chats only for site binding confirmation; WhatsApp optional/disabled for v0.1. | Onboarding + Platform | ONB-005, ONB-006, ONB-010 | test_onboarding_telegram_start.py, test_onboarding_telegram_group_binding.py | Decision D-078. |
| (NEW) REQ-ONB-006 | Onboarding emits operational events for group binding, connector auth/backfill, mapping decisions, gate outcomes, and completion. | Onboarding | ONB-006, ONB-007, ONB-008, ONB-009, ONB-010, ONB-011 | test_onboarding_cleanroom_gate.py, test_onboarding_backfill.py, test_onboarding_xero_mapping.py, test_onboarding_activation.py | Event taxonomy update. |
| (NEW) REQ-ONB-007 | Provider onboarding admin role can create tenants/sites, bind groups, invite/deactivate staff, run gates, and activate; RBAC enforced for all actions. | Onboarding + Platform | ONB-004, ONB-005, ONB-006, ONB-011, ONB-012 | test_onboarding_staff_management.py, test_onboarding_telegram_group_binding.py, test_onboarding_activation.py | RBAC matrix update. |
