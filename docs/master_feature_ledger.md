# Master Feature Ledger (Hospo-OS)

This ledger is the **complete feature inventory**. It exists to prevent drift when building agents in separate chats.

Conventions:
- **Must** = required for initial production-candidate version
- **Should** = strongly recommended
- **Could** = optional / later

## Platform (shared) — Must

- **Canonical data model in BigQuery**
  - Raw zone in GCS (immutable payloads/PDFs/CSVs)
  - Canonical BQ tables (site, service_day, checks, reservations, inventory, labour, invoices, etc.)
  - Metrics marts / materialized features
- **Connector framework**
  - Vendor adapters (POS, inventory, reservations, accounting, rota, marketing, energy)
  - Normalization into canonical model
  - Idempotency + retries + rate limits
- **Deterministic orchestration**
  - Pub/Sub event bus + Cloud Workflows + Cloud Scheduler
  - Trigger matrix per agent (event-driven + scheduled)
- **Insight/Task contracts**
  - Standard schemas for Insights, Tasks, Evidence links, Approvals, Audit logs (system_contracts.md)
- **RBAC**
  - Per-site scoping with tenant-wide roles (rbac_matrix.md)
  - PII minimisation (security_privacy.md)
- **Notification + approvals**
  - WhatsApp (Twilio) + dashboard
  - Severity policy, rate limits, quiet hours (notifications_policy.md)
  - Approvals routed to the correct role and site
- **Onboarding**
  - Tenant + site setup
  - Connector credentials (OAuth, API keys)
  - Mapping: sites, revenue centres, categories, units, recipes, suppliers
  - Targets: GP bands, labour targets, service KPIs, VAT cadence
- **Auditability**
  - Record every recommendation, approval/rejection, and action (who/when/why)
  - Evidence links to source documents (GCS) and queries (BQ)

## Platform — Should

- Cost metering per tenant/agent (LLM tokens, query scans, notifications)
- Data quality tests (nulls, duplicates, missing days, unit mismatches)
- Backfill tooling and replay of events
- Multi-tenant anonymised benchmarking dataset (optional later)

---

## Agent: Service Sentinel (Live Ops) — Must

- Real-time service monitoring from POS/table/reservations (and KDS if available)
- Detect delays: greet time, drinks, starters/mains ticket times, table dwell
- Predictive escalation: backlog signals imply future delays (deterministic heuristics + optional LLM summarisation)
- VIP/allergy flags in briefing (allergy details pulled on-demand)
- Service recovery recommendations (manager touch, comps suggestions with approval)
- Shift summary: service anomalies, comps/voids, lessons learned
- Guardrails: no autonomous guest-facing actions without approval (except pre-approved low-risk scripts)

## Agent: Reservations YRO (Yield & Reservations Orchestration) — Must

- Recommend availability adjustments to increase covers without overstretching team
- Channel-mix optimisation: maximise direct bookings vs aggregator fees (OpenTable etc.)
- Pacing guardrails: prevent overbooking and kitchen overload
- Auto service briefings: VIPs, allergies, notes (voice-to-text optional)
- Autonomy: recommend + approval (no full automation by default)

## Agent: Margin Guardian (F&B Margin) — Must

- Actual vs Theoretical (AvT) variance calculation post-stocktake
- Investigation tree: count error, unit mismatch, missed items, recipe integrity, supplier price creep, waste/shrink, transfers/credits, comps/staff meals policy
- Batch recipe expansion (multi-level)
- Supplier price movement impact quantification
- Menu engineering using contribution margin and popularity; category-level views
- Output: ranked drivers, £ impact, recommended fixes, tasks (approval-gated)

## Agent: Prep Planner (PPP) — Must

- Forecast-driven prep quantity suggestions (uses reservations + historical)
- Station-level prep plan and schedule (what to prep, when)
- Yield checks (weigh in/out) with baseline comparisons
- Optional: capture prep labour time and feed to menu engineering

## Capability: Basket Builder — Should

- Convert forecast/menu plan into purchasing requirements
- Deduct on-hand inventory; suggest order quantities
- Export/submit as suggested order in inventory/procurement tool (approval)

## Agent: Labour Optimizer — Must

- Demand forecasting for covers/sales by daypart
- Schedule recommendations and staffing guides by role
- Productivity metrics (rev per labour hour, covers per server, etc.)
- Real-time suggestions (cut/extend shifts) with approval
- UK nuance: tronc/service charge treatment configurable; compliance checks

## Agent: Virtual Controller — Must

- Inbound invoice ingestion (per-tenant address via specialist inbound provider)
- Invoice extraction to structured lines + categorisation (deterministic + learn from overrides)
- Duplicate invoice detection
- Recurring charge detection
- Overhead anomaly detection normalized by covers/sales
- VAT tracking (standard scheme default) + due date reminders + cashflow risk flags
- Daily/weekly/month-end controller packs (dashboard + WhatsApp summaries)
- Invoice lookup ("what was invoice 111 for?") with evidence link to PDF

## Agent: Overhead Sentinel — Must

- Non-F&B overhead taxonomy and consistent categorisation across clients
- Identify price creep and outliers in laundry, waste, consumables, subscriptions, repairs, merchant fees, utilities
- Detect new/changed subscriptions and recurring charges
- Provide negotiation/retender suggestions (recommend only)

## Agent: Demand Driver — Should

- Campaign planning and performance optimisation (Mailchimp/Airship)
- Reservation source mix tracking (direct vs aggregator)
- Suggestions to fill low-demand periods without margin destruction
- Content planning (data-driven creative allowed)
- Guardrails: approvals for campaigns and discounts

## Agent: Facilities Optimizer — Should

- Energy usage ingestion (smart meters/bills) and anomaly detection
- kWh/cover benchmarks, overnight usage flags
- Maintenance reminders and basic ROI on efficiency improvements
- Optional: IoT gateway later (not required)

## Agent: Compliance Guardian — Could (exception-based)

- HACCP checklist monitoring and exception alerts
- Optional photo verification (vision AI) for obvious issues
- Audit packs for inspections

## Agent: Executive Advisor — Should

- Cross-agent synthesis into a single owner action list
- Cross-site benchmarking and outlier detection
- Strategic risks/opportunities with evidence
- Conflict resolution guidance (e.g., marketing vs capacity)

---

## Explicit exclusions (Must)

- No dish ideation / recipe invention / menu item creation.
- No autonomous sensitive decisions without approval (pricing, staffing, guest comps, supplier switches).
---

## Addendum (2026-01-12) — Virtual Controller v0.1 scope lock

This addendum records the **approved** v0.1 Virtual Controller feature set and clarifies overlap with Overhead Sentinel.

### Virtual Controller — v0.1 (approved)
- Email invoice ingestion + **bulk manual upload** (multi-file)
- Document type classification: invoice / credit note / **supplier statement** / other
- Invoice & credit note extraction: header + **line items** with deterministic validation and evidence links
- Supplier statement parsing (Option B): extract referenced invoice list; **never treat statement as spend**
- Statement reconciliation: missing invoices create **GM tasks**
- Supplier invoice coverage monitor (cadence learning + missing invoice tasks)
- Overheads monitoring (merged): weekly variable + monthly fixed; normalised by covers/sales; **percent-based thresholds** with human approval; incomplete coverage produces **low-confidence** alerts (not suppressed)
- Recurring charge detection; Owner notified based on **% of sales** impact threshold (not absolute)
- GRN under-delivery discrepancy loop (when inventory connector exists): immediate site (GM) tasks + credit recovery tracking
- VAT due-date reminders + advisory cash buffer risk (read-only)
- WhatsApp + dashboard notifications following severity/quiet-hours/during-service policy
- Auditability: evidence bundles, computed £ impact, confidence, next steps, approvals, and audit log

### Overhead Sentinel — status update
- For v0.1, Overhead Sentinel capabilities are delivered **inside Virtual Controller** (see decisions D-023/D-026).
- A separate Overhead Sentinel agent/module remains a possible future packaging choice if/when separation is useful.

### Proposed (later): Quantity spike detection
- Detect unusually large quantity purchases for specific consumables (e.g., takeaway containers) where item ID + units are reliable (prefer inventory systems).
- Logged as **proposed** in decisions D-029.


### Margin Guardian — status update (2026-01-13)
Margin Guardian planning is now aligned to the **standard artifact set** (PRD Spec + Build Plan + Ralph) and the following accepted decisions:

- **Variance source mode (default v0.1):** inventory-led variance ingestion (MarketMan), not Hospo-led AvT recomputation (see decisions D-033).
- **Two margin views:** inventory-reported + invoice-adjusted (re-costed) view with explicit coverage % (D-033, D-032).
- **Automation-first mapping:** supplier invoice/PO line items are mapped to inventory items automatically when confidence is high; humans only confirm low-confidence, high-impact mappings with a hard cap (default 20) per cycle (D-036; also see Margin Guardian config schema).
- **Root-cause essentials included in v0.1:** stock count anomaly detection and recipe integrity checks are part of investigations (v0.1 scope).
- **LLM narrative included in v0.1:** LLM is used for summarising deterministic findings into operator-friendly language under strict schema and materiality gates (v0.1 scope; see D-035 for MCP policy).

Canonical v0.1 artifacts:
- PRD Spec: `prds/prd_margin_guardian_v0.1.json` (+ pointer `prds/prd_margin_guardian.json`)
- Build Plan: `build_plans/build_plan_margin_guardian_v0.1.json`
- Ralph PRD: `ralph/prd_margin_guardian_v0.1.json`
- Config schema: `docs/schemas/margin_guardian_config.schema.json`
- Golden scenarios: `docs/GOLDEN_SCENARIOS_MARGIN_GUARDIAN.md`
### Margin Guardian — status update (2026-01-13, v0.2 operator calibration)
Updates based on operator calibration decisions D-037/D-038/D-039:

- **Unified config model (Option A):** configuration is now standardised via:
  - `docs/schemas/tenant_config.schema.v0.2.json`
  - `docs/schemas/site_config.schema.v0.2.json`
  - with Margin Guardian config under `agents.margin_guardian`.
- **Alerting thresholds:** baseline-adaptive per site; cold-start uses pp + % of sales (no absolute £ defaults).
- **Menu engineering:** low-sales items are surfaced as candidates even when below classification sample sizes; high-ticket guardrails apply.

Canonical v0.2 artifacts:
- PRD Spec: `prds/prd_margin_guardian_v0.2.json` (+ pointer `prds/prd_margin_guardian.json`)
- Build Plan: `build_plans/build_plan_margin_guardian_v0.2.json`
- Ralph PRD: `ralph/prd_margin_guardian_v0.2.json`
- Config schemas:
  - `docs/schemas/tenant_config.schema.v0.2.json`
  - `docs/schemas/site_config.schema.v0.2.json`
  - `docs/schemas/margin_guardian_config.schema.v0.2.json`
  - `docs/schemas/margin_guardian_site_overrides.schema.v0.2.json`


---

## Update (2026-01-13) — Margin Guardian operator calibration refinements (v0.3)

- Margin Guardian config block updated to v0.3:
  - High-ticket menu handling is percentile-based (no absolute £ default) (D-040).
  - Cold-start margin alert defaults confirmed (D-041).
- Unified core tenant/site schemas bumped to v0.3 and pointer schemas added (`*.latest.json`) (D-042).

---

## Agent: Action Hub (Action Builder + Tracker) — Must

- **Unified action capture into tasks** (management-only v0.1)
  - WhatsApp (Twilio) capture via explicit command (e.g., `task:`) to create a Task with evidence.
  - Optional ambient WhatsApp capture into **Task Candidates** (triage queue) for low-signal, ad hoc messages.
  - Manual Task Candidate creation in dashboard (for "verbal in service" / "someone's head").
  - Inbound tasks from other Hospo-OS agents remain in canonical `tasks` table and are tracked the same way.

- **Task Candidates (triage queue)**
  - Candidate list by site with accept / dismiss / merge-to-existing.
  - Deterministic routing suggestions (bucket → role) and default due dates.

- **Task tracking + follow-through**
  - Weekly digest (WhatsApp + dashboard) per role/site listing top priorities (WIP-limited) with links to evidence.
  - Due-soon and overdue detection with escalation chain (configurable, service-window aware).
  - **Due-date aware acknowledgement** (no acknowledgement spam): ack required only when due-soon/overdue; implicit ack via updates.

- **Continuous improvement loop**
  - On task closure, prompt for "prevent recurrence" actions and generate follow-up candidates/tasks (e.g., update checklist/SOP, run root-cause review) when appropriate.
  - Repeat-issue detection using deterministic signatures (bucket + keyword fingerprint) over a configurable lookback.

- **Governance + auditability**
  - RBAC-enforced visibility for tasks/candidates.
  - Immutable audit log entries for: capture, routing, triage decisions, status changes, escalations, and notifications.

## Agent: Action Hub — Should (deferred)

- Meeting notes ingestion (structured action extraction) with high-confidence "Actions" parsing.
- Email-to-task via a dedicated forwarding address (no passive monitoring).
- LLM-enabled task breakdown suggestions (subtasks) under strict schema + cost gates.
- Cross-site rollup views (multi-site themes, repeated issues across sites).

## Agent: Action Hub — Could (later)

- Two-way sync with third-party task tools (Asana/Trello/ClickUp/Notion) via an abstraction layer.
- Voice note capture and transcription (kitchen-safe capture) into candidates.
- Semantic similarity (embeddings) for better repeat detection (still evidence-first, deterministic thresholds).


---

## Additions (2026-01-26) — Telegram-first pilots (Action Hub v0.2)

- **Telegram is the primary interaction UI** for v0.1 pilots (D-050):
  - DM-first task cards with inline buttons for updates.
  - Optional in-group acknowledgement on capture (no task details).
  - Editable messages for paginated task lists (`/mytasks`) and triage queues (`/triage`).

- **Task Card drafts (human confirm)** (D-051):
  - Explicit capture (bot tag, /task, email forward) → draft → confirm → task.
  - Auto-promotion is feature-flagged and off by default.

- **Cadence → Action Hub link** (D-052):
  - Shift report Follow Ups / Actions section creates **candidates** only, capped per report with overflow behaviour.

- **Attachments as evidence** (D-053):
  - Telegram photos/docs and email attachments stored in GCS and linked in evidence bundles.


---

## Agent: Onboarding (Provider-led) — Must (v0.1 pilots)

- **Tenant + site setup wizard (provider-led)**
  - Create tenant + sites; confirm timezone (Europe/London default) and service windows.
  - Bind Telegram chats (site managers group, optional FOH/BOH groups, provider DM).
- **Connector credential capture + health checks**
  - Toast (POS) + OpenTable (reservations) + Xero (accounting) initial targets.
  - Deterministic connectivity checks; failure outputs clear remediation steps.
- **Mapping + categorisation loop**
  - Revenue centres → sites; payment types; menu/item category maps (when needed).
  - Xero supplier and account mapping; supplier canonicalisation (Brakes vs Brakes Ltd).
  - Clarification loop: provider-first, then client only when necessary.
- **Thresholds/targets onboarding**
  - Default and per-site overrides for Cadence and Action Hub (reminder timings, report templates, approvals).
  - Finance targets (labour % target, COGS %) stored in config (not prose).
- **Cleanroom go-live gate**
  - Validate that core data is flowing (last 14 days sales, last 14 days bookings, sample invoice PDFs).
  - Validate that prompts can be delivered in Telegram and acknowledgements recorded.
  - Produce onboarding completion report.

---

## Agent: Cadence Engine (Forecasting + Shift Reports + Weekly Review) — Must (v0.1)

- **Shift reports (per service)**
  - Prompt claim in Telegram managers group (optional pin/unpin); DM completion.
  - Autofill covers/sales/bookings/weather where possible; allow 'pending' for labour cost until close.
  - Configurable template via module library; **cap 7 modules** default.
  - Voice input for narrative modules with async STT + typed fallback.
  - Mandatory Follow Ups / Actions section; feeds Action Hub candidates (capped).
  - Partial submission support for FOH/BOH split at deadline.
- **Weekly forecasting**
  - Mobile-first forecast entry page: day × service grid; covers×SPH default driver.
  - Preload context: last comparable actuals, last forecast variance, bookings + booking pace.
  - Deterministic suggestion engine with confidence and reason codes.
  - Versioning + optional approval workflow.
  - Optional derived targets (labour %, COGS %) when configured.
- **Weekly review**
  - Telegram prompt with KPI snapshot + variance commentary modules.
  - Versioned submission; Follow Ups / Actions feed Action Hub candidates.

---

## Agent: Cadence Engine — Should (later)

- Weekly/monthly trend spotting across reports with strict cost caps (LLM summariser).
- Attachment capture within shift reports (photos of incidents/maintenance).
- Scenario-based forecasting (best/base/worst) with event overlays.
---

## Update (2026-01-26) — Organisational Memory (org_memory) v0.1

**Why it exists:** make SOPs/handbooks + operational narratives (shift reports, weekly reviews, tasks) recallable with both:
- **Structured search** (site/date/type filters), and
- **Semantic search** (vector) with strict **evidence citations**.

**Operator UX (Telegram-first pilots):**
- Managers ask questions in Telegram DM (e.g., “the fridge is leaking, what do I do?”).
- The agent replies with a short, actionable answer **grounded in retrieved tenant evidence**, plus citations/snippets and buttons:
  - Show sources
  - Helpful / Not helpful
  - Create task (handoff to Action Hub, draft + confirm)
  - Create knowledge-gap (candidate task to update SOPs)

**Key constraints / guardrails:**
- Default mode is **tenant evidence only** (no general internet answers unless enabled later).
- RBAC enforced before retrieval; finance/HR sources are restricted and disabled by default.
- Cost controls: embeddings + answer generation are capped and logged.

**Artifacts:**
- PRD: `prds/prd_org_memory.json` → `prds/prd_org_memory_v0.1.json`
- Build plan: `build_plans/build_plan_org_memory_v0.1.json`
- Ralph: `ralph/prd_org_memory_v0.1.json`

---

## Update (2026-01-27) — Telegram auth baseline + quiet hours + message builder (v0.1 hardening)

**Telegram identity binding (security + UX):**
- Staff cannot self-onboard by choosing roles/sites.
- Access is granted via single-use invite links (`/start <token>`) created by admins.
- Non-onboarded Telegram users are ignored for sensitive commands and callbacks.

**Quiet hours (engagement protection):**
- Quiet hours are now explicit config (`tenant_config.notification_policy`) with optional site overrides.
- Non-urgent notifications are queued and delivered at digest/send window.

**Telegram message limits (reliability):**
- All agent outputs must use a shared TelegramMessageBuilder to paginate/truncate and avoid 4096-char failures.

**Schemas:**
- Tenant/site config schema pointers bump to v0.9 to validate these policies.


---

## Addendum 2026-01-27 — Action Hub Alerts Inbox enhancements
- Alerts Inbox: Open/Back flows (active vs history separation)
- Confirmations with Undo + View history links
- P1 unread alert reminder policy
- Draft TTL expiry (anti-zombie)

## Addendum 2026-01-27 — Cadence voice guardrails
- Max single clip seconds default 60 (configurable)
- Final summary granular editing per module + bounded re-record

## Addendum 2026-01-27 — Provider ops
- Provider SuperAdmin onboarding status view (minimal dashboard)


## Action Hub (Telegram-first) — Must (v0.1)

- **Telegram DM Home Panel (pinned)**: To‑Do / Inbox / Create Task (managers) / Help
- **To‑Do list** (paginated editable message)
- **Inbox with tabs**:
  - **Review** (drafts + candidates + reassignment requests)
  - **Alerts** (agent-generated signals; Open → Create task)
- **Message templating**: TASK/REVIEW/ALERT prefixes to reduce cognitive load

---

## Update (2026-01-30) — Onboarding Agent v0.1.2 (Telegram-first provider workflow)

**Why it exists:** provider-led onboarding is the critical path to go-live; the onboarding agent standardises setup, validation, and cleanroom gating.

**Operator UX (Telegram-first):**
- Provider onboarding operator runs the flow in **Telegram DM** with dashboard visibility.
- Group chats are used only for site binding confirmation and permission checks.
- Approvals and audit trails are anchored in the dashboard.

**Key capabilities (v0.1.2):**
- Tenant/site creation, config drafts, and schema validation.
- Connector auth + health checks with daily status tracking.
- Backfill windows with raw storage and canonical normalisation.
- Mapping clarifications with provider-first decisions and escalation to client when needed.
- Cleanroom gate (pass/fail) with report artifacts, then activation and config pinning.

**Artifacts:**
- PRD: `prds/prd_onboarding.json` -> `prds/prd_onboarding_v0.1.2.json`
- Build plan: `build_plans/build_plan_onboarding.json`
- Ralph: `ralph/prd_onboarding_v0.1.2.json`
