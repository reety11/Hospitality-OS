# Hospo-OS Decisions Log
_Last updated: 2026-01-09_
This log captures the product, platform, and operational decisions that govern Hospo-OS. It is intended to be the **canonical source of truth** for PRDs and agent builds.
## How to use
- PRDs MUST reference this file and the agent registry before implementing features.
- When a decision changes, append a new entry (do not rewrite history).
- Use the YAML version for tooling/automation.

---
## D-001: Target customer segment
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Primary focus UK-based premium casual + fine dining restaurants and small groups (1–10 sites), with secondary applicability to 10–30 site groups.
- **Rationale:** Matches founder network and early consultancy sales motion; still allows patterns from larger operators to inform design.
- **Implications:**
  - Design for higher service complexity (reservations, pacing, wine, VIPs) vs QSR.
  - Prioritise margin leakage + labour productivity + cashflow over high-volume QSR optimisations.
- **Owner:** Product

---
## D-002: ROS positioning
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** ROS is an intelligence + coordination layer on top of existing hospitality systems; does not replace POS, inventory, accounting, reservations, etc.
- **Rationale:** Restaurants already have systems; the pain is connecting them into actionable decisions.
- **Implications:**
  - Integrate via APIs/exports; build canonical model in BigQuery.
  - Outputs are diagnoses, priorities, tasks, and approved actions—not dashboards.
- **Owner:** Product

---
## D-003: Commercial motion + pricing guardrails
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Initial go-to-market is consultancy-assisted deployment; longer-term modular SaaS. Indicative pricing £100–£300 per site/month.
- **Rationale:** Allows rapid iteration/hardening in live environments; supports SMB willingness-to-pay.
- **Implications:**
  - Cost controls on LLM usage are mandatory.
  - Modular licensing + per-site metering required.
- **Owner:** Commercial

---
## D-004: Operator interface
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Primary operator channel is WhatsApp plus a simple dashboard UI. Approvals happen in the web UI.
- **Rationale:** WhatsApp is the default comms tool for UK restaurant teams; dashboard provides auditability + approvals.
- **Implications:**
  - Build NotificationProvider abstraction; Twilio WhatsApp first.
  - Build RBAC and an approval queue in dashboard.
- **Owner:** Product/UX

---
## D-005: Approver roles and scoping
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Approvals usually by Owner, GM, Head Chef, or Exec Chef depending on action; RBAC is per-site with cross-site roles for owners/executives.
- **Rationale:** Matches restaurant operating reality and data segregation needs.
- **Implications:**
  - Per-site access control enforced in API + UI + queries.
  - Audit log of approvals and agent recommendations.
- **Owner:** Product/Security

---
## D-006: GCP project + tenancy layout
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Single GCP project named Hospo-OS; use BigQuery dataset-per-tenant (client group).
- **Rationale:** Dataset-per-tenant reduces cross-tenant leakage risk; simplifies deletion/export and incident containment.
- **Implications:**
  - Terraform module to provision dataset, tables, and IAM per tenant.
  - Optional anonymised benchmark dataset later.
- **Owner:** Platform

---
## D-007: Core cloud stack (Google-first)
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Use Vertex AI Gemini for LLM, BigQuery for structured data, GCS for files, Gemini File Search for document retrieval; orchestrate with Cloud Run + Pub/Sub + Cloud Workflows + Cloud Scheduler; manage secrets via Secret Manager; infra via Terraform.
- **Rationale:** Production-grade IAM and auditability; keeps LLM use bounded; aligns with consultant-led rollout and later SaaS.
- **Implications:**
  - BQ does deterministic maths; Gemini for reasoning/narrative within strict schemas.
  - All agents run as Cloud Run services behind Workflows.
- **Owner:** Platform

---
## D-008: Deterministic vs LLM boundary
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Deterministic computation and checks (BQ/SQL + code) are the default; LLM is used for: (a) summarising findings, (b) prioritising actions, (c) disambiguating mappings with strict structured outputs, and (d) drafting operator-friendly narratives. LLM never fabricates numbers.
- **Rationale:** Reliability, cost control, and auditability; restaurants require accounting-grade outputs.
- **Implications:**
  - Investigation trees are finite and testable; stop conditions + confidence scoring required.
  - LLM calls are threshold-gated and schema-validated.
- **Owner:** Platform/Product

---
## D-009: Orchestration approach
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Use deterministic orchestration (events + schedules) rather than an LLM orchestrator. Optional later: a thin Conductor to reconcile/prioritise agent outputs.
- **Rationale:** Predictable execution, retries, idempotency, and compliance/audit trails.
- **Implications:**
  - Each agent PRD includes trigger matrix + alert policy.
  - Cross-agent coordination happens through shared 'Insight' and 'Task' contracts.
- **Owner:** Platform

---
## D-010: Data retention policy
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Finance docs/ledger-derived records retained 7 years. Ops data retained 3 years hot in BQ with longer archive in GCS (Parquet).
- **Rationale:** Supports seasonality and multi-year analysis while controlling scan costs and simplifying GDPR obligations.
- **Implications:**
  - Partitioned BQ tables + scheduled archiving jobs.
  - Tenant offboarding requires deletion workflow.
- **Owner:** Security/Platform

---
## D-011: GDPR handling of guest allergy data
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Allergy details fetched on-demand from reservations systems; avoid long-term storage of allergy free-text in Hospo-OS.
- **Rationale:** Allergy information may be treated as sensitive personal data; minimise retention footprint.
- **Implications:**
  - Store only flags and platform IDs in BQ; short-lived cache if required.
  - Briefings pull fresh data close to service.
- **Owner:** Security/Product

---
## D-012: Messaging provider sequencing
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Start with Twilio WhatsApp for speed; design adapter to migrate later to Meta WhatsApp Cloud API; consider Telegram as optional adapter (adoption risk).
- **Rationale:** Fastest time-to-value; preserve option to reduce unit message costs later.
- **Implications:**
  - NotificationProvider interface with implementations per channel.
  - Cost metering by tenant and channel.
- **Owner:** Platform/Product

---
## D-013: Invoice ingestion path for controller
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Use per-tenant inbound invoice email address; ingest attachments via specialist inbound email provider (SendGrid/Mailgun-style) webhook to Cloud Run; store PDFs in GCS and extracted lines in BQ.
- **Rationale:** Avoids client Gmail OAuth friction; reliable and testable; supports consultancy rollout.
- **Implications:**
  - Idempotency keys per message + attachment.
  - Human approval for actions derived from invoices as needed.
- **Owner:** Platform

---
## D-014: VAT management baseline
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Controller includes VAT estimation and cashflow awareness. Default assumption: Standard VAT scheme is most common; period frequency configurable per tenant.
- **Rationale:** VAT payments/repayments are major predictable cash events for UK restaurants.
- **Implications:**
  - Store VAT snapshots; alert on upcoming due dates and projected cash risk.
  - No automatic VAT submission/payments; recommendations only.
- **Owner:** Finance/Product

---
## D-015: Initial integration targets (v1 priority)
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** POS: Toast, Lightspeed. Reservations: OpenTable, SevenRooms. Accounting: Xero. Inventory/procurement: MarketMan then Fourth. Workforce: Rotaready then Fourth. Marketing: Mailchimp and Airship.
- **Rationale:** Matches likely client base and provides a concrete path for connector hardening.
- **Implications:**
  - Connector contract interfaces standardised; adapters per vendor.
  - Agents read from canonical BQ model rather than hitting vendor APIs directly.
- **Owner:** Product/Platform

---
## D-016: Agent PRD strategy
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Maintain one PRD per agent plus a shared platform/system contracts spec; avoid a single mega-PRD across all agents.
- **Rationale:** Improves testability and evolvability; reduces coupling; enables unattended loops per agent.
- **Implications:**
  - Shared schemas in docs/; each PRD references authoritative artifacts.
  - Cross-agent messaging uses structured Insight/Task envelopes.
- **Owner:** Engineering/Product

---
## D-017: Margin Guardian baseline assumptions
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Recipes are sourced from inventory system as primary source-of-truth; recipe quality varies (often B/C); batch recipes common. Stocktakes weekly or monthly; weekly expected among Margin Guardian buyers. Wine-by-glass POS items map to pour sizes; beverage managed in same inventory tool.
- **Rationale:** Matches UK operational reality for target segment.
- **Implications:**
  - Margin Guardian onboarding includes configurable treatment of transfers/comps/staff meals/credits.
  - Menu engineering supports CM-only and optional prep labour costing.
- **Owner:** Product

---
## D-018: Margin Guardian autonomy limits
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Margin Guardian suggests price changes and tasks; it does not auto-adjust orders, send supplier negotiation packs, or block selling items without approval.
- **Rationale:** High risk and strategic sensitivity; keep human-in-the-loop.
- **Implications:**
  - Task proposals require approval before creation (or can be created after approval).
  - Recommendations include estimated impact ranges and confidence.
- **Owner:** Product

---
## D-019: System boundaries (explicit exclusions)
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** No menu item creation/ideation or recipe invention. No replacing human judgement for sensitive decisions without approval.
- **Rationale:** Maintain operator control and reduce liability; stay aligned with augmentation philosophy.
- **Implications:**
  - Menu engineering allowed (pricing/mix/layout) but not dish ideation.
  - Guardrails enforced at tool/action layer.
- **Owner:** Product

---
## D-020: Development process (Codex + Ralph loops)
- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Use Ralph-style looped agentic coding with small story increments, append-only progress log, cleanroom gates, and preflight checks for required CLIs (e.g., terraform).
- **Rationale:** Improves unattended reliability; avoids getting stuck on missing system dependencies.
- **Implications:**
  - Add scripts/preflight.sh and ensure validate scripts don't require unavailable tools unless preflight passes.
  - Final gates should be loop-owned when possible (e.g., cleanroom tests).
- **Owner:** Engineering

---

## D-021: Default GCP region

- **Date:** 2026-01-09
- **Status:** accepted
- **Decision:** Default GCP region for Hospo-OS resources is **europe-west2 (London)** unless a client requires a different region.
- **Rationale:** UK customer base; data residency expectations; reduces latency to UK systems/users.
- **Implications:**
  - Terraform modules default to europe-west2.
  - Allow per-tenant override only when explicitly required.
- **Owner:** Platform

---

## Open questions
- Notification quiet-hours policy defaults (per role/site) for WhatsApp.
- Default region for GCP resources (recommend europe-west2 London unless overridden).
- Standardised treatment templates for transfers/comps/staff meals/credits across common client types.
- Whether to introduce Telegram adapter (adoption testing).

## Template for new decision entries
- **ID:** D-XXX
- **Date:** YYYY-MM-DD
- **Status:** proposed | accepted | deprecated
- **Title:** Short description
- **Decision:** What we decided
- **Rationale:** Why
- **Implications:** What this changes (schemas, infra, ops)
- **Owner:** Product | Platform | Engineering | Security | Commercial
---
## D-022: Canonical agent ID and naming for finance controller
- **Date:** 2026-01-12
- **Status:** accepted
- **Decision:** Use **`virtual_controller`** as the canonical agent ID everywhere (registry, events, datasets, PRD story IDs). The human-friendly name remains “Financial Controller”. `financial_controller` is treated as a **legacy alias only** (must not create a second agent).
- **Rationale:** Prevents accidental duplication (two agents) and keeps contracts stable across docs, code, and deployments.
- **Implications:**
  - Story/requirement prefixes use `VC-*`.
  - PRD spec file name is versioned under `prds/prd_virtual_controller_v0.1.json`.
- **Owner:** Product + Platform

---
## D-023: Merge Overhead Sentinel v0.1 scope into Virtual Controller
- **Date:** 2026-01-12
- **Status:** accepted
- **Decision:** For v0.1, deliver Overhead Sentinel capabilities **inside** Virtual Controller rather than as a separate deployable agent/module.
- **Rationale:** Reduces build overhead and drift; overhead detection is tightly coupled to invoice ingestion and categorisation in early deployments.
- **Implications:**
  - Overhead Sentinel remains a conceptual capability and may later re-emerge as a separate agent/module if needed.
  - Feature flags should allow future separation without schema breakage.
- **Owner:** Product

---
## D-024: Invoice ingestion channels and processing cadence (v0.1)
- **Date:** 2026-01-12
- **Status:** accepted
- **Decision:** v0.1 supports **email ingestion + bulk manual upload** (multi-file). Extraction/classification is **scheduled-window processing** with an expectation of “processed within 24 hours” for most clients. A manual “Process now” path is a **Should** feature.
- **Rationale:** Matches operator reality (invoices not processed instantly), lowers cost, and improves reliability.
- **Implications:**
  - Ingestion is immediate (store evidence + emit event); extraction runs on a schedule (default 4x/day).
  - WhatsApp/photo ingestion is deferred (v0.2+).
- **Owner:** Product + Platform

---
## D-025: Supplier statements are first-class documents (not spend)
- **Date:** 2026-01-12
- **Status:** accepted
- **Decision:** Supplier monthly statements are classified as **`supplier_statement`**, parsed to extract the referenced invoice list (Option B), and **never treated as spend**. If a statement references invoices not present in Hospo-OS, create a **GM task** listing missing invoice numbers/amounts/dates with statement evidence.
- **Rationale:** Prevents false overhead alerts and materially improves invoice completeness in hospitality workflows.
- **Implications:**
  - New event types and BQ table(s) for statement references.
  - GM tasks must include sufficient context even if GM cannot open financial PDFs by default.
- **Owner:** Product

---
## D-026: Overheads monitoring defaults (v0.1)
- **Date:** 2026-01-12
- **Status:** accepted
- **Decision:** Overhead monitoring runs **weekly for variable categories** and **monthly for fixed/contract categories**. Thresholding is **percent-based** (variance + impact as % of sales) with optional GBP floors; thresholds are calibrated from historical data and require human approval. If invoice coverage is incomplete, alerts are still produced but marked **low confidence** (not suppressed). If covers are missing/unreliable, fall back to **net sales** for normalisation.
- **Rationale:** Reduces noise across diverse client sizes; keeps humans in the loop; handles common “missing invoice” reality without hiding issues.
- **Implications:**
  - Category driver mapping (covers vs sales vs fixed) becomes onboarding configuration.
  - Subscription/recurring charge changes notify Owner when impact exceeds a **% of sales** threshold (not absolute).
- **Owner:** Product

---
## D-027: Accountant collaboration model (v0.1)
- **Date:** 2026-01-12
- **Status:** accepted
- **Decision:** Accountants do **not** log into Hospo-OS in v0.1. Accounting-system interaction (Xero) is **read-only**. Hospo-OS may produce **pre-drafted emails** for the Owner to send to accountants (approval-gated).
- **Rationale:** Matches small business reality and avoids complex access models early.
- **Implications:**
  - Finance issues route primarily to Owner; GM handles site-operational finance tasks.
  - No write-backs to Xero in v0.1.
- **Owner:** Product

---
## D-028: Under-delivery (GRN discrepancy) handling
- **Date:** 2026-01-12
- **Status:** accepted
- **Decision:** If inventory systems provide GRN discrepancies (received qty differs from PO qty), Virtual Controller creates an **immediate task to the site (GM)** and tracks whether a credit note is later received.
- **Rationale:** Credit recovery is a major leakage point in hospitality; immediate follow-up increases recovery rates.
- **Implications:**
  - Optional inventory connector contract for GRN discrepancies.
  - During-service notifications may allow this category (configurable).
- **Owner:** Product

---
## D-029: Quantity spike anomaly detection (purchase quantities) — proposed
- **Date:** 2026-01-12
- **Status:** proposed
- **Decision:** Add “quantity spike” detection for specific consumables (e.g., packaging) where item identity and units are reliable (prefer inventory item IDs). Trigger tasks when weekly quantity deviates materially vs baseline even if invoice total is masked.
- **Rationale:** Catches ordering mistakes and leakage not always visible in invoice totals.
- **Implications:**
  - Requires reliable quantity + unit (best from inventory/GRN).
  - Should be feature-flagged and enabled only when data quality is sufficient.
- **Owner:** Product

---
## D-030: Standard agent artifact set (PRD Spec + Build Plan + Ralph)
- **Date:** 2026-01-12
- **Status:** accepted
- **Decision:** Every Hospo‑OS agent build must produce a consistent set of artifacts:
  - **PRD Spec (implementation contract):** `prds/prd_<agent_id>_vX.Y.json` (canonical)
  - **Build Plan (executable story map):** `build_plans/build_plan_<agent_id>_vX.Y.json`
  - **Ralph PRD (Ralph loops input):** `ralph/prd_<agent_id>_vX.Y.json` (or legacy `ralph/prd.json` only for Virtual Controller)
  - **Pointer file (recommended):** `prds/prd_<agent_id>.json` points to the latest versioned PRD Spec
- **Rationale:** The PRD Spec is the contract; the Build Plan is the incremental execution plan; the Ralph PRD is the format Codex/Ralph needs. Splitting them reduces build drift and makes each agent build reproducible in a fresh chat.
- **Implications:**
  - Do not add new agent PRDs under the legacy `PRDs/` directory.
  - New agent chats should treat `prds/` + `build_plans/` + `ralph/` as the “way forward”.
  - Pointer files may be updated; versioned files are immutable.
- **Owner:** Product + Engineering

---
## D-031: Golden rules are configuration (schemas are canonical)
- **Date:** 2026-01-12
- **Status:** accepted
- **Decision:** Operator “golden rules” (thresholds, quiet hours, materiality, confidence cutoffs, etc.) must be codified as configuration schemas:
  - Tenant defaults: `docs/schemas/tenant_config.schema.json`
  - Site defaults: `docs/schemas/site_config.schema.json`
  Markdown “golden rules” documents are **contextual guidance** and may drift; numeric defaults in prose are not authoritative.
- **Rationale:** Prevents drift between prose and implemented behaviour; makes onboarding explicit and testable; supports per-tenant calibration.
- **Implications:**
  - When a new agent introduces new thresholds/policies, add them to schemas (or add an agent-specific config schema) and record defaults + rationale in this decisions log.
  - Update `docs/OPERATOR_GOLDEN_RULES*.md` as explanatory material, but do not implement from it unless the schema matches.
- **Owner:** Product + Platform

---
## D-032: Invoice-derived costs are canonical for margin (Margin Guardian)
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** For margin analytics, **unit costs should be sourced from supplier invoices** ingested by the Virtual Controller (invoice header/line datasets). Inventory/procurement system item price lists are treated as secondary and may be stale.
- **Rationale:** Procurement tools often rely on manual price updates which are inconsistently maintained; invoices reflect the actual prices paid and are more current.
- **Implications:**
  - Margin Guardian should read invoice line data (Virtual Controller output) as the canonical cost source when available.
  - Margin Guardian must maintain an invoice-line → purchase-order-line → inventory-item mapping (automated where possible, human-confirm for low-confidence).
  - Reports must show **coverage** (what % of spend/variance is recosted using invoice data) and clearly label assumptions.
- **Owner:** Product + Ops

---
## D-033: Margin variance is inventory-led; “invoice-adjusted” recosting is a second view
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** Margin Guardian uses the inventory system’s AvT variance outputs as the **primary variance truth** (v0.1), and produces a second “invoice-adjusted” view by re-costing inventory-reported quantities using invoice-derived unit costs (per D-032).
- **Rationale:** Rebuilding full AvT from first principles requires extensive setup (exclusions, free stock, family meals, etc.) that inventory systems already manage; inventory-led variance reduces onboarding friction and mismatch disputes.
- **Implications:**
  - Default v0.1 = **Inventory-led variance ingestion** (e.g., MarketMan ingredient/SKU variance exports).
  - Margin Guardian produces **two margin numbers** where possible:
    - Inventory-reported margin/variance
    - Invoice-adjusted margin/variance (subset coverage + explicit caveats)
  - Hospo-computed AvT (outside inventory) remains a fallback mode for future versions and/or systems that cannot export variance detail.
- **Owner:** Product + Engineering

---
## D-034: Menu analysis uses multiple time windows with confidence gating
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** Menu performance analysis must support multiple lookback windows (default: 7 / 28 / 90 days). Alerts should be driven by a primary operational window (default: 28 days) with minimum sample thresholds and confidence gating.
- **Rationale:** Operators need early visibility on underperforming dishes; longer windows remain useful for strategic stability but are too slow for day-to-day decisions.
- **Implications:**
  - Menu reports may display 7/28/90-day views.
  - Any push notification/alert must meet minimum sample-size criteria (units sold / revenue / service days) to avoid noise.
  - All thresholds must be configurable per tenant/site via configuration schemas.
- **Owner:** Product + Ops

---
## D-035: BigQuery MCP is optional dev tooling, not a production dependency
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** The official BigQuery MCP server/tooling may be used for development or diagnostics, but Hospo‑OS agents must not require MCP to run in production. Production agents must use controlled, parameterised BigQuery jobs/queries.
- **Rationale:** MCP is an LLM-facing query surface; relying on it in production increases security and cost risks and weakens deterministic guarantees.
- **Implications:**
  - No production workflow should depend on ad hoc LLM-driven BigQuery queries.
  - If MCP is used in dev environments, access should be read-only and tightly scoped.
- **Owner:** Platform


---
## D-036: Supplier item mapping is automation-first with capped human confirmation
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** When mapping supplier invoice/PO line items to inventory items (for invoice-derived costing and price tracking), Hospo‑OS must use an automation-first workflow:
  - Auto-accept high-confidence matches.
  - Request human confirmation only for low-confidence, high-impact candidates.
  - Enforce a hard cap per cycle/run (default 10–20 per site) to avoid operator overload.
  - Prefer invoice↔PO line matching (invoice → PO line → inventory item) when PO linkage exists, as this reduces ambiguity compared to matching against the full inventory universe.
- **Rationale:** Manual mapping does not scale and will not be maintained by busy teams. The product must remain useful with imperfect setup while progressively improving mapping coverage through small, high-leverage confirmations.
- **Implications:**
  - Mapping tables must store match_method, confidence, and provenance; all overrides must be audit logged.
  - Packs must show mapping coverage explicitly; invoice-adjusted views must be labeled as partial when coverage is low.
  - Connector contracts should expose PO references where available.
- **Owner:** Product + Ops + Platform
---
## D-037: Unified multi-agent tenant/site configuration (Option A)
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** Hospo‑OS will use a unified configuration model for all agents:
  - **Tenant config (core):** `docs/schemas/tenant_config.schema.v0.2.json`
  - **Site config (core):** `docs/schemas/site_config.schema.v0.2.json`
  - Per-agent settings live under a namespaced block: `agents.<agent_id>`.
  - Agent-specific schemas are referenced from the core schemas, e.g.:
    - `docs/schemas/virtual_controller_config.schema.v0.2.json`
    - `docs/schemas/margin_guardian_config.schema.v0.2.json`
    - `docs/schemas/margin_guardian_site_overrides.schema.v0.2.json`
- **Rationale:** Operators should complete one onboarding configuration per tenant and per site. This reduces drift and prevents every new agent build from inventing its own configuration surface.
- **Implications:**
  - The legacy VC-only schemas remain for history/backward compatibility:
    - `docs/schemas/tenant_config.schema.json` (Virtual Controller legacy)
    - `docs/schemas/site_config.schema.json` (legacy title; retained)
  - New agents MUST extend the v0.2 core schemas via `agents.<agent_id>`.
  - Onboarding should validate tenant/site config JSON against the v0.2 schemas.
- **Owner:** Product + Platform

---
## D-038: Margin alert thresholds are baseline-adaptive (avoid absolute £ defaults)
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** Margin Guardian alerting thresholds MUST be adaptive to each site’s historical performance:
  - Default strategy: **baseline-adaptive** using per-site historical distributions (e.g., P1≈p95, P2≈p90).
  - Cold-start (insufficient history) uses **percentage-points** and **% of sales** thresholds (not absolute £), and is configurable.
- **Rationale:** Absolute £ thresholds are not portable across sites; what is “huge” for one site can be irrelevant for another. Baseline-adaptive thresholds reduce noise and improve trust.
- **Implications:**
  - `docs/schemas/margin_guardian_config.schema.v0.2.json` defines the alerting strategy and cold-start defaults.
  - Baseline computation must persist the metrics required for alerting (variance_pp, variance_pct_sales, variance_gbp) and record the lookback window used.
- **Owner:** Product + Ops

---
## D-039: Menu engineering must surface low-sales items (not only high-volume items)
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** Menu engineering must analyse all items and explicitly surface low-sales candidates:
  - Quadrant classification (Stars/Puzzles/etc) may require a minimum sample size (e.g., 30 units in 28 days).
  - Items below that threshold must still appear in the menu pack as **low-sales candidates** when they are both low-volume and low total contribution (percentile-based), with guardrails for high-ticket items (e.g., wines).
- **Rationale:** If an item sells ~1/day over a 28-day window, it may warrant review even if sample size is low. Operators need to see poor performers sooner than 90 days.
- **Implications:**
  - `docs/schemas/margin_guardian_config.schema.v0.2.json` defines low-sales review rules (units threshold, contribution percentiles, high-ticket handling).
  - Alerts should generally be bundled into weekly menu packs (P2) unless other thresholds are breached.
- **Owner:** Product + Ops

---
## D-040: High-ticket menu handling must be percentile-based (avoid absolute £ thresholds)
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** Margin Guardian must avoid absolute £ thresholds when treating items as “high-ticket” for low-sales review, because price levels vary widely across tenants and sites (premium vs casual).
  - Default definition: **top percentile of avg selling price within category** (configurable; default p85).
  - If a category has too few items to compute a stable percentile, fall back to a **global menu price percentile**.
  - An absolute threshold may exist only as an optional override, not as the default.
- **Rationale:** Absolute “high-ticket = £X” breaks immediately across different price points and would cause incorrect suppression or over-flagging of items.
- **Implications:**
  - `docs/schemas/margin_guardian_config.schema.v0.3.json` defines `menu_engineering.low_sales_review.high_ticket` using percentile-based logic.
  - Menu packs must show the effective high-ticket definition (mode + percentile) used for the run.
- **Owner:** Product + Ops

---
## D-041: Operator calibration defaults for cold-start margin alerting (starting point)
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** Margin Guardian’s starting defaults for cold-start alert thresholds are accepted as:
  - **P1:** 3.0pp OR 2% of sales
  - **P2:** 2.0pp OR 1% of sales
  These are starting defaults only; per-tenant overrides are expected after baseline calibration.
- **Rationale:** Early deployments should be usable without historical baselines while avoiding fragile absolute £ thresholds.
- **Implications:**
  - Encoded in `docs/schemas/margin_guardian_config.schema.v0.2.json` and carried forward in v0.3.
  - Baseline-adaptive strategy remains the default once sufficient history exists (D-038).
- **Owner:** Product + Ops


---
## D-042: Core config schemas version bump to v0.3 + 'latest' pointer schemas
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** The unified core configuration schemas have been bumped to v0.3, and non-versioned pointer schemas are provided to reduce drift:
  - Core (versioned): `docs/schemas/tenant_config.schema.v0.3.json`, `docs/schemas/site_config.schema.v0.3.json`
  - Pointers: `docs/schemas/tenant_config.schema.latest.json`, `docs/schemas/site_config.schema.latest.json` (and similar pointers for agent blocks)
- **Rationale:** Versioned schema files must remain immutable, but agents/PRDs should be able to reference a stable “latest” schema name when appropriate.
- **Implications:**
  - New PRDs/build plans MAY reference pointer schemas (`*.latest.json`) for convenience, but production onboarding should pin to a versioned schema at the moment of tenant activation.
  - Existing v0.2 configs remain valid; v0.3 is recommended for new tenants and for Margin Guardian menu calibration improvements.
- **Owner:** Product + Platform

---
## D-043: Margin Guardian price creep surfacing + noise control
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** For Margin Guardian price creep:
  - Default surfacing is a **daily digest** (bundled watchlist) rather than immediate messages.
  - Alerts are **increases-only** by default; decreases are shown in dashboard/weekly packs as “wins”.
  - Materiality is expressed as **% of weekly F&B sales** (size-normalised) rather than absolute £ defaults.
  - Volatile items use persistence gating: require an increase to appear on **2 consecutive invoices** before it is eligible for alerting, when an item is volatile (auto-detected by unit-cost CV) or in a configured volatile-category list.
- **Rationale:** Absolute thresholds and immediate surfacing do not scale across different site sizes and cause notification fatigue. A digest + size-normalised materiality keeps signal high.
- **Implications:**
  - Config: `tenant_config.agents.margin_guardian.price_creep.*`
  - Scheduled trigger: daily digest default 09:00 local (tenant-configurable).
- **Owner:** Product + Ops

---
## D-044: Price creep alert thresholds — starting defaults pending pilot validation
- **Date:** 2026-01-13
- **Status:** proposed
- **Decision (proposed):** Use the following starting defaults for price creep alerting (all tenant-configurable):
  - **P1:** single item impact ≥ **0.20%** of weekly F&B sales OR total impact ≥ **0.50%**
  - **P2:** single item impact ≥ **0.10%** OR total impact ≥ **0.25%**
  - min % increase: **8%**
  - min confidence: **0.85**
- **Rationale:** Operator is initially unsure of ideal values; these defaults are conservative and size-normalised, and should be tuned using early client history.
- **Implications:**
  - Defaults are encoded in `docs/schemas/margin_guardian_config.schema.v0.4.json`.
  - Treat as provisional; tune during onboarding/pilots and record updates as new decisions.
- **Owner:** Product + Ops

---
## D-045: Price creep alert thresholds — accepted starting defaults
- **Date:** 2026-01-13
- **Status:** accepted
- **Decision:** The price creep alert thresholds defined in **D-044** are accepted as **starting defaults** (tenant-configurable):
  - **P1:** single item impact ≥ **0.20%** of weekly F&B sales OR total impact ≥ **0.50%**
  - **P2:** single item impact ≥ **0.10%** OR total impact ≥ **0.25%**
  - min % increase: **8%**
  - min confidence: **0.85**
- **Rationale:** Operator calibration confirmed these are appropriate as initial defaults. They remain configurable and should be tuned per tenant using site history, but they are no longer treated as “proposed”.
- **Implications:**
  - Implementers should treat these defaults as the v0.4 canonical starting point.
  - Any future changes must be recorded as new decisions (do not edit D-044/D-045).
- **Owner:** Product + Ops

---
## D-046: Action Hub (Action Builder + Tracker) — new agent
- **Date:** 2026-01-16
- **Status:** accepted
- **Decision:** Introduce a new agent, **Action Hub (`action_hub`)**, responsible for converting operational issues into owned actions and ensuring follow-through.
- **Rationale:** Hospitality teams are time-poor and rely on WhatsApp + meetings; actions are lost, accountability is unclear, and one-off fixes do not become continuous improvement.
- **Implications:**
  - Action Hub operates on shared **Task** and **Alert** contracts and adds **Task Candidates** (triage queue) for low-signal sources.
  - v0.1 is **management-only** (GM/Owner/Ops roles). General staff assignment is deferred.
  - v0.1 capture source is **WhatsApp (Twilio)** + Hospo-OS dashboard; meeting notes and email capture are **Should** (deferred).
  - The dashboard is the **system of record** for tasks and approvals; WhatsApp is for capture and lightweight check-ins.
- **Owner:** Product

---
## D-047: Due-date aware acknowledgement (no acknowledgement spam)
- **Date:** 2026-01-16
- **Status:** accepted
- **Decision:** Action Hub uses a **due-date aware acknowledgement** model:
  - A task only requires acknowledgement when it becomes **due-soon** (default window configurable) or **overdue**.
  - Acknowledgement SLA is **48 hours** after entering the due-soon window (configurable).
  - Acknowledgement is **implicit**: any meaningful update (status change, due date change, reassignment, comment) counts.
  - No separate WhatsApp message is sent just to ask for acknowledgement by default (notifications are digest-based).
- **Rationale:** Requiring acknowledgement for tasks due weeks away creates unnecessary admin load; hospitality managers are rarely at a desk.
- **Implications:**
  - Ack/escalation thresholds are encoded in `docs/schemas/action_hub_config.schema.v0.1.json` (not prose).
  - Escalations trigger only when a task is due-soon/overdue and stale.
- **Owner:** Product + Ops

---
## D-048: Action Hub configuration is added to unified tenant/site config schemas
- **Date:** 2026-01-16
- **Status:** accepted
- **Decision:** Action Hub configuration lives in unified config:
  - `tenant_config.agents.action_hub`
  - optional per-site overrides: `site_config.agents.action_hub`
  and is governed by schema pointers:
  - `docs/schemas/action_hub_config.schema.latest.json`
  - `docs/schemas/action_hub_site_overrides.schema.latest.json`
  - `docs/schemas/tenant_config.schema.latest.json`
  - `docs/schemas/site_config.schema.latest.json`
- **Rationale:** Prevents drift; keeps thresholds and routing policy explicit and testable.
- **Implications:**
  - `tenant_config.schema.v0.5.json` and `site_config.schema.v0.5.json` introduce the Action Hub blocks.
  - `.latest.json` pointers may be updated; versioned schemas are immutable.
- **Owner:** Platform

---
## D-049: Action Hub v0.1 dashboard-first task management (no third-party task app dependency)
- **Date:** 2026-01-16
- **Status:** accepted
- **Decision:** Action Hub v0.1 uses the Hospo-OS dashboard as the minimal task system-of-record (create/triage/update/close).
- **Rationale:** External task apps introduce account provisioning, sync drift, and implementation complexity; Hospo-OS needs an auditable, RBAC-enforced record.
- **Implications:**
  - Third-party task app integrations (Asana/Trello/ClickUp/Notion) are deferred.
  - Action Hub may add a lightweight API abstraction so future sync can be added without rewriting core logic.
- **Owner:** Product + Engineering


---

## D-050: Telegram-first operator channel for v0.1 pilots (with dashboard as system-of-record)
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** For v0.1 pilots, primary operator interaction is **Telegram** (DM + group threads) with a **mobile-first Hospo-OS dashboard** as the system-of-record and oversight surface. WhatsApp remains a potential future channel via NotificationProvider but is not required for v0.1.
- **Rationale:** Telegram offers high bot flexibility (inline buttons, editable messages, group tooling) and supports fast, low-friction workflows for time-poor site teams; dashboard preserves auditability and RBAC.
- **Implications:**
  - Implement a Telegram adapter in NotificationProvider.
  - Task creation, updates, reminders, and check-ins should be doable in Telegram DM; the dashboard must still reflect the source-of-truth state.
  - WhatsApp/Twilio integration is deferred unless a pilot demands it.

---

## D-051: Action Hub v0.2 Task Card confirmation in Telegram DM (explicit capture)
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** When the bot is explicitly invoked (Telegram mention/tag, /task, or forwarded email), Action Hub creates a **Task Card draft** and sends it to the invoker in **Telegram DM for confirmation** before creating a Task (default). Optional: a short in-group acknowledgement without task details.
- **Rationale:** Reduces erroneous tasks, prevents group-thread noise, and preserves human-in-the-loop while still minimising typing.
- **Implications:**
  - Introduce `ah_task_drafts` and strict LLM extraction schema; drafts expire.
  - Inline buttons handle confirm/cancel and common updates (complete/blocked/update/request reassign).
  - Auto-promotion (no confirm) is a disabled-by-default, feature-flagged enhancement.

---

## D-052: Shift report follow-ups create candidates (capped) by default
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** Shift reports must include a dedicated **Follow Ups / Actions** section. Action Hub only processes that section by default to create **Task Candidates** (not Tasks), with **per-report caps** and an **overflow candidate** to prevent spam. Safety-critical items can bypass caps.
- **Rationale:** Shift reports are high-value context but can generate noise; focusing on follow-ups keeps workload realistic and keeps site teams from being punished for writing detailed reports.
- **Implications:**
  - Candidate caps, overflow behaviour, and safety bypass are configurable in `tenant_config.agents.action_hub.capture.shift_reports.*`.
  - Candidate triage remains GM/Head Chef-led; no expectation that staff investigate variances at end of shift.

---

## D-053: Attachments are first-class evidence for tasks and candidates
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** Tasks and candidates may include attachments (photos, PDFs, documents) captured from Telegram messages and forwarded emails. Attachments are stored in GCS and referenced via evidence bundles.
- **Rationale:** Attachments are often the “missing context” that makes tasks actionable and auditable (maintenance photos, invoices, supplier emails).
- **Implications:**
  - Store raw media in GCS with restricted access; keep only pointers/excerpts in BQ.
  - Surface attachment presence in Telegram task cards (e.g., 📎 count) and in dashboard evidence views.
---

## D-054: Introduce an Onboarding Agent (provider-led) as mandatory for v0.1 pilots
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** Add a dedicated **Onboarding Agent** (`onboarding`) responsible for tenant/site setup, connector credential capture, mapping, and a cleanroom go-live gate. Onboarding is primarily **provider-led** with a structured clarification loop; client users are only pulled in when necessary.
- **Rationale:** v0.1 success depends on getting connectors, mappings, and thresholds correct without overwhelming site teams; onboarding work must be guided, auditable, and repeatable.
- **Implications:**
  - Standard artifacts for `onboarding` must exist (PRD Spec + Build Plan + Ralph + pointer).
  - Onboarding config lives under `tenant_config.agents.onboarding` and optional `site_config.agents.onboarding`.
  - Onboarding produces a “cleanroom gate” report before enabling production workflows.

---

## D-055: Introduce Cadence Engine (forecasting + shift reports + weekly review) with Telegram-first UX
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** Add a new agent `cadence_engine` responsible for:
  1) weekly forecasting entry + approvals + versioning,
  2) per-service shift reporting with low-friction capture,
  3) weekly performance review capture.
  For v0.1 pilots, shift reports and weekly reviews are **Telegram-first** (group claim + DM completion), while forecasting uses a **mobile-first web UI** launched via Telegram deep links.
- **Rationale:** These operational rituals are high leverage but currently fragmented and not recallable. Telegram-first maximises adoption for time-poor teams; a simple web grid is best for numeric forecasting.
- **Implications:**
  - Standard artifacts for `cadence_engine` must exist (PRD Spec + Build Plan + Ralph + pointer).
  - Cadence records are stored as structured, versioned objects in BigQuery, enabling future semantic search.

---

## D-056: Shift report templates are configurable using a module library with a hard cap (default 7)
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** Shift reports are defined by a **module library** (pre-built categories). Each tenant/site selects which modules appear in their shift report template, up to a hard cap:
  - default **max_modules = 7** (configurable).
  Templates may be **single-author** or **FOH/BOH split** (configurable).
- **Rationale:** Different restaurant styles need different reporting, but unlimited templates create drift and friction. A capped library preserves flexibility while keeping completion fast.
- **Implications:**
  - Template configuration is stored in `tenant_config.agents.cadence_engine.shift_reports.*` with optional site overrides.
  - The Follow Ups / Actions module remains mandatory (see D-052).

---

## D-057: Shift report prompting is deadline-aware with gentle reminders (not policing)
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** Default timings:
  - Shift report claim prompt appears **45 minutes before** scheduled service end.
  - Submission deadline is **02:00 local** the next day (configurable).
  Cadence uses **gentle, minimal reminders** and avoids repeated nudges during service or after a report is claimed but not started (claim-hold policy).
- **Rationale:** The product’s purpose is to reduce friction and make reporting recallable—not to micromanage staff. Teams must retain agency.
- **Implications:**
  - Reminder cadence and pin/unpin behaviour are configurable per site.
  - Missed/partial submissions are logged and can be surfaced as trends (not immediate blame).

---

## D-058: Voice is supported for shift report modules using async STT with typed fallback
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** For v0.1, voice input is enabled for shift report narrative modules only. The system uses an **asynchronous speech-to-text pipeline**:
  - users can record the next answer while earlier audio is transcribing,
  - final confirmation shows the transcribed text for edit/submit,
  - if STT is unavailable or caps are exceeded, the bot must instruct: **“Voice transcription is currently unavailable, please type your response.”**
- **Rationale:** Voice reduces end-of-shift friction and captures richer detail. Async UX masks latency. Typed fallback prevents blocked workflows.
- **Implications:**
  - STT cost caps are enforced via config (tenant/site).
  - No voice for task updates in Action Hub v0.1 (kept simple); voice can be expanded later.

---

## D-059: Forecasting default driver is Covers × SPH with booking pace awareness when available
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** Default forecast driver is **covers and SPH** (sales derived), at **day + service** granularity. Cadence shows **booking pace visualisation**: current bookings vs expected final bookings based on historical pickup curves (when sufficient booking snapshot history exists).
- **Rationale:** Covers and SPH are intuitive for operators and map to controllable levers. Booking pace prevents systematic under-forecasting when the forecast is created days in advance.
- **Implications:**
  - Booking snapshots are stored daily to build pace curves.
  - When pace history is insufficient, the UI must show low confidence and fall back to baseline-only suggestions.

---

## D-060: Unified tenant/site schemas bump to v0.7 to include Onboarding + Cadence Engine config blocks
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** Update schema pointers:
  - `docs/schemas/tenant_config.schema.latest.json` → `tenant_config.schema.v0.7.json`
  - `docs/schemas/site_config.schema.latest.json` → `site_config.schema.v0.7.json`
  to reference:
  - `onboarding_config.schema.v0.1.json`
  - `cadence_engine_config.schema.v0.1.json`
  (and corresponding site override schemas), while preserving Action Hub v0.2 references.
- **Rationale:** Prevent drift by ensuring new agent thresholds and policies are validated and discoverable via canonical schema pointers.
- **Implications:**
  - Versioned schemas are immutable; new agents require schema bumps.

---

## D-061: Organisational Memory v0.1 is evidence-first (structured + semantic) with strict citations and RBAC
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** Introduce a new agent `org_memory` that provides Telegram-first Q&A and searchable knowledge over:
  - uploaded SOPs/handbooks/policies,
  - operational narratives (shift reports, weekly reviews),
  - task history (titles/descriptions/updates),
  under strict **RBAC** and site scoping. Answers must be **grounded in retrieved tenant evidence** and include citations/snippets.  
  By default, **no “internet knowledge”** answering is permitted when evidence is missing; the assistant must respond with a no-evidence template and offer a **knowledge gap** candidate/task instead.
- **Rationale:** Knowledge exists but is not recallable; evidence-first retrieval reduces hallucinations and makes outputs auditable and coachable.
- **Implications:**
  - LLM (if enabled) may only summarise retrieved passages under a strict schema with citations.
  - “Create task from answer” hands off to Action Hub as a draft and requires DM confirmation by default.
  - All costs (embeddings/answers) are capped via config schemas.

---

## D-062: Unified tenant/site schemas bump to v0.8 to include Organisational Memory config blocks
- **Date:** 2026-01-26
- **Status:** accepted
- **Decision:** Update schema pointers:
  - `docs/schemas/tenant_config.schema.latest.json` → `tenant_config.schema.v0.8.json`
  - `docs/schemas/site_config.schema.latest.json` → `site_config.schema.v0.8.json`
  to reference:
  - `org_memory_config.schema.v0.1.json`
  - `org_memory_site_overrides.schema.v0.1.json`
  while preserving references for Action Hub v0.2, Onboarding v0.1, and Cadence Engine v0.1.
- **Rationale:** Prevent drift by ensuring new agent thresholds and policies are validated and discoverable via canonical schema pointers.
- **Implications:**
  - New tenants must validate configs against v0.8 schemas.
  - Versioned schemas remain immutable; further agent additions require future bumps.

---

## D-063: Telegram user identity binding is invite-token based (no self-serve role selection by default)
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** A Telegram user may only interact with Hospo-OS after a secure identity binding step using a **single-use invite token** delivered via Telegram deep-link (`/start <token>`). Unknown users cannot self-select tenant/site/role in v0.1.
- **Rationale:** Prevent unauthorized access and accidental misbinding; reduce support burden and improve trust.
- **Implications:**
  - Onboarding provides `/invite_staff` (admin-only) to generate invite links and `/deactivate_user` for removals.
  - Bot ignores (or returns a non-sensitive “not onboarded” response to) non-whitelisted users for sensitive commands and callbacks.
  - All bindings are audited and reversible.

---

## D-064: Quiet hours are configurable and enforced across notification channels
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** Tenant-wide quiet hours and queueing strategy are defined in config (`tenant_config.notification_policy`), with optional site overrides (`site_config.notification_policy`). During quiet hours, only severities in `bypass_severities` (default P0) may deliver immediately; all others are queued for the digest/send window.
- **Rationale:** Avoid bot muting/uninstalls due to off-hours noise (especially overnight invoice runs).
- **Implications:**
  - Notification sending is mediated by a deterministic scheduler/queue respecting local time windows.
  - Shift-report prompts are governed by Cadence Engine workflow timing (not the general quiet-hours queue), unless explicitly configured.

---

## D-065: Every metric output must state data freshness (“as of” timestamp)
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** Any bot or dashboard output that presents a financial/operational metric must include an explicit **“Data updated as of …”** timestamp (UTC and local if shown), and must not imply real-time precision when upstream systems are delayed.
- **Rationale:** Prevent trust loss when users expect “live” data but connectors sync on schedules or have latency.
- **Implications:**
  - Standard card rendering templates include `as_of` lines.
  - When freshness is unknown, the system must say so and explain the likely sync cadence.

---

## D-066: Telegram message size limits must be handled via deterministic pagination/truncation
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** All Telegram outbound messages must be constructed through a TelegramMessageBuilder that enforces platform limits (e.g., 4096 char message limit) using deterministic pagination (editable messages + next/prev) or safe truncation with “view more” links.
- **Rationale:** Prevent runtime failures and broken formatting for long summaries (invoice/shift report digests).
- **Implications:**
  - Rendering utilities must be shared across agents.
  - Tests must include oversized payload fixtures.

---

## D-067: LLM outputs must be schema-validated with bounded repair retries
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** Any LLM output intended to become a persisted record (task draft, extraction, summary) must be validated against its JSON schema. If validation fails, the system performs a bounded **repair loop** (default 2 retries, configurable) by providing the validation error back to the model to correct the JSON.
- **Rationale:** Strict schemas are valuable but brittle without a controlled recovery path.
- **Implications:**
  - Repair attempts and failures are logged and cost-metered.
  - After max retries, fall back to human confirm/edit flow or deterministic minimal record creation (where safe).

---

## D-068: Attachments and voice notes are persisted immediately; dashboard access uses signed URLs
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** Any Telegram attachment/voice note required as evidence must be immediately downloaded and stored in GCS; Telegram URLs must not be relied upon. Dashboard access to GCS objects uses signed URLs with short TTL (default 1 hour, configurable).
- **Rationale:** Telegram media URLs can expire/be inaccessible; signed URLs reduce leakage risk.
- **Implications:**
  - Store only GCS URIs in records; generate signed URLs on demand.
  - Add contract tests for attachment ingestion and signed URL generation.

---

## D-069: Unified tenant/site schemas bump to v0.9 (quiet hours + LLM repair + signed URL controls + onboarding invite config)
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** Update schema pointers:
  - `docs/schemas/tenant_config.schema.latest.json` → `tenant_config.schema.v0.9.json`
  - `docs/schemas/site_config.schema.latest.json` → `site_config.schema.v0.9.json`
  to include explicit config blocks for:
  - `notification_policy` (quiet hours + queueing),
  - `llm_runtime` (schema repair attempts),
  - `storage_security` (signed URL TTL),
  and to reference agent config schemas via their `*.latest.json` pointers.
- **Rationale:** Prevent drift and ensure the most failure-prone operational policies are validated and discoverable in canonical config.
- **Implications:**
  - New tenants validate against v0.9 schemas.
  - Versioned schemas remain immutable; future changes require v0.10+.


## D-064 — Alerts Inbox in Action Hub (Telegram-first)
- Action Hub supports a first-class **Alerts Inbox** for agent-generated alerts (e.g., Virtual Controller).
- Alerts are not tasks. Users can **Open** to read details without acting; status tracks NEW/READ/SNOOZED/ASSIGNED/DISMISSED/TASK_CREATED.
- **Create task** is only available after **Open**. Users can **Snooze**, **Dismiss** (if allowed), or **Assign** the alert to another user.
- Inbox list is paginated via editable Telegram messages; detail view includes a **Back** button to return to the list without handling.


---

## D-070: Alerts Inbox decision numbering correction (supersedes stray duplicate header)
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** The authoritative decision IDs remain chronological. `D-064` is **Quiet hours**. A stray duplicate header titled “Alerts Inbox in Action Hub” was appended in error in a prior patch. The Alerts Inbox decision is captured by:
  - the working contract addendum `hospo_os_action_hub_alerts_inbox_addendum_v0_1_2026-01-27.md`, and
  - the canonical Action Hub PRD version bump (v0.2.2+).
- **Rationale:** Keep decision IDs unambiguous for build gating and reviewer trust.
- **Implications:** Implementation and tests must follow the addendum + latest PRD/build plan; do not treat the duplicate header text as authoritative.

---

## D-071: “Where did it go?” guardrails require history deep links + short undo windows
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** Telegram list views (My To‑Do, Inbox) show **active/unhandled** items by default. After a handle action (complete/dismiss), the bot must send a short confirmation with:
  - **Undo** (short TTL, default 10 minutes configurable), and
  - **View history (web)** deep link to the dashboard.
- **Rationale:** Prevent panic and loss of trust when items disappear from editable list messages.
- **Implications:** Dashboard must expose filtered “history” routes; undo actions are audited.

---

## D-072: P1 Alerts must re-notify if unread beyond SLA (configurable) 
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** Alerts with severity in configured P1 set (default: safety + urgent margin) must trigger a reminder DM if they remain **NEW** beyond `p1_unread_reminder_after_hours`. Optional escalation may reassign/notify another role if still unread after `p1_unread_escalate_after_hours`.
- **Rationale:** Reduce “alerts ignored because tasks feel more real” failure mode.
- **Implications:** Reminder frequency is bounded and respects quiet hours unless explicitly bypassed.

---

## D-073: Pending-confirm task drafts must expire automatically (anti-zombie drafts)
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** Task drafts awaiting confirmation must expire after `pending_confirm_ttl_hours` (default 24) and be excluded from active Telegram lists. The bot may optionally delete or mark the old draft message as expired.
- **Rationale:** Prevent clutter, confusion, and accidental backlog growth.
- **Implications:** A deterministic scheduled job must expire drafts; expirations are audited.

---

## D-074: Voice input is capped and editable per-module (Cadence Engine)
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** Cadence Engine voice notes are limited by config (default max 60 seconds). Users can correct transcripts via:
  - per-module **Edit text** in the final summary, and optionally
  - per-module **Re-record** (bounded by config; triggers new STT call).
- **Rationale:** Control costs and improve report quality without adding friction mid-flow.
- **Implications:** STT calls must be metered; long audio is rejected with a clear message.

---

## D-075: Provider “SuperAdmin” onboarding view is required for multi-tenant operations
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** The dashboard must include a minimal Provider/SuperAdmin view showing tenant onboarding status (connector health + last sync + errors + gate status) to avoid scaling-by-SQL/chat.
- **Rationale:** Onboarding is the operational bottleneck; visibility is the survival mechanism.
- **Implications:** RBAC must restrict to Provider role; links must drill into tenant and connector detail.

---

## D-076: Tasks created from shift reports must deep-link back to the originating report
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** Any task created from shift report follow-ups must carry a clickable reference to `shift_report_instance_id` in:
  - the task’s evidence bundle, and
  - the web dashboard task detail view (“View source shift report”).
- **Rationale:** Preserve context so tasks remain meaningful and auditable.
- **Implications:** Dashboard routes must support shift report detail view; Telegram task cards may include a “View source” link when available.



---

## D-077: Action Hub Telegram UX is two-surface (To‑Do + Inbox) with Inbox tabs (Review/Alerts)
- **Date:** 2026-01-27
- **Status:** accepted
- **Decision:** In Telegram DM, Action Hub exposes only two primary operator surfaces: **To‑Do** (tasks assigned to the user) and **Inbox** (decision/review items). Inbox contains two tabs: **Review** (drafts/candidates/reassign requests) and **Alerts** (agent-generated signals). Commands (/todo, /inbox) are optional aliases; free-text DM is ignored unless within a prompted flow.
- **Rationale:** Reduce friction and cognitive load for hospitality teams while preserving full backend functionality.
- **Implications:** /triage and /drafts become aliases to Inbox→Review filtered views; no separate “triage” surface in Telegram.

---

## D-078: Onboarding agent uses Telegram-first operator channel
- **Date:** 2026-01-30
- **Status:** accepted
- **Decision:** Onboarding operator workflows (invites, bindings, gate outcomes, activation) are delivered via **Telegram DM** and the dashboard. WhatsApp is not used for onboarding in v0.1 pilots; group chat usage is limited to site binding confirmation where required.
- **Rationale:** Keep a single operator channel and avoid cross-channel drift during onboarding.
- **Implications:** Notifications policy and agent registry must reflect a Telegram-first override for onboarding.

---

## D-079: Agent registry supports per-agent channel overrides (onboarding set to Telegram-first)
- **Date:** 2026-01-30
- **Status:** accepted
- **Decision:** The agent registry may declare per-agent channel overrides. For `onboarding`, primary operator channels are **telegram** + **web_dashboard**, with approvals anchored in the dashboard.
- **Rationale:** Some agents require stricter channel contracts than global defaults.
- **Implications:** RBAC and notification routing must reference the onboarding operator role and Telegram-first delivery.
