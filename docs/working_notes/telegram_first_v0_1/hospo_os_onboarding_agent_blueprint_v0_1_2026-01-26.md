# Hospo‑OS v0.1 — Onboarding Agent Blueprint (Telegram‑First)  
**Date:** 2026‑01‑26  
**Status:** Working spec (plain English + implementable contracts)

This blueprint defines the **Onboarding Agent**: the thing that makes new tenants go live without chaos, and keeps setup consistent so you (the provider) don’t become permanent support.

It is written for a coding agent to implement with minimal guessing.

---

## 0) What the Onboarding Agent does (one sentence)
The Onboarding Agent turns a new client into a **validated, test-passed configuration + connected data feeds + working Telegram workflows**, and then keeps day‑to‑day changes (new staff, new sites, config tweaks) controlled and auditable.

---

## 1) v0.1 scope (Must)

### 1.1 Tenant + site setup
- Create tenant + site records (IDs, display names, timezone/currency).
- Produce **tenant_config** and **site_config** JSON that validate against:
  - `docs/schemas/tenant_config.schema.latest.json`
  - `docs/schemas/site_config.schema.latest.json`
- Store a pinned config version at activation (per decisions log).

### 1.2 Telegram workspace setup (primary UI)
- Register bot for the tenant.
- Collect and validate Telegram IDs for:
  - site managers group(s)
  - optional FOH/BOH manager split groups (if used)
  - ops leadership group (optional)
- Ensure bot has required permissions (pin messages, delete its own messages, read group messages if needed).
- Define and test DM flows:
  - “My tasks”
  - “Triage queue”
  - “Start shift report”
  - “Submit shift report”
  - “Create task from tag”
  - “Email-to-task confirmation” delivery

### 1.3 Connectors (v0.1: OpenTable + Toast + Xero)
- OpenTable: connect + pull bookings + covers + pacing.
- Toast: connect + pull sales + payments + (if available) labor hours.
- Xero: connect + pull 12 months of GL + invoices/bills + contacts + tracking categories if used.

### 1.4 Cadence Engine setup (minimum)
- Service windows per site (lunch/dinner; days of week; close time).
- Shift report schedule:
  - prompt appears **45 mins before end** of service (config)
  - deadline **02:00 next day** local (config)
  - FOH/BOH split optional
  - module categories max **7** per report (config)
- Forecast schedule (weekly): next week forecast entry window, day-by-day and service granularity.

### 1.5 Action Hub setup (minimum)
- Managers-only direct task creation.
- Triage routing defaults:
  - BOH staffing + kitchen equipment → Head Chef
  - BAR + finance disputes → GM
  - non-food procurement → GM
- Candidate caps/overflow/dedupe/bundling enabled with defaults (configurable).
- Email-to-task intake enabled (first-line instruction) with DM confirm.

### 1.6 Virtual Controller / Overhead Sentinel setup (minimum)
- Xero mapping readiness:
  - VAT scheme + filing frequency
  - bank accounts used for ops + VAT
  - overhead category mapping baseline
- Supplier dedupe + categorisation workflow:
  - provider-first clarifications
  - client clarifications only when necessary

### 1.7 Memory setup (minimum)
- Upload SOPs/handbook/docs into a tenant “memory library”.
- Build both:
  - structured doc index (metadata)
  - semantic search index (vector)

### 1.8 Go‑live verification (“Cleanroom Gate”)
Before activation is marked “LIVE”, onboarding must pass deterministic checks:
- connectors authenticate and return sample data
- Telegram bot can DM key roles and read required group signals
- test shift report submission works end-to-end
- follow-ups create candidates and route to GM/Head Chef correctly
- test tagged message produces DM confirmation card and creates task
- test email forward produces DM confirmation card and preserves attachments
- baseline dashboards can load (at least one site view)

---

## 2) Operating model (who does what)

### Roles (minimum)
- **Provider Onboarding Admin** (you initially)
- **Client Admin** (Owner or GM)
- **GM (site)**
- **Head Chef (site)**

### v0.1 stance
- Provider does most setup.
- Client users confirm only what they must (role/site identity; a few mapping clarifications).
- After go-live: provider **does not triage BAU**.

---

## 3) Onboarding phases (workflow)

### Phase 0 — Kickoff (10–20 mins)
Inputs:
- tenant name + sites
- primary contacts (GM + Head Chef)
- confirmation of systems: OpenTable, Toast, Xero (yes/no)

Outputs:
- tenant_id, site_id(s)
- onboarding workspace created (Telegram + internal records)

### Phase 1 — Telegram foundations
- Create required groups (client action):
  - “Site Managers — {site}”
  - Optional: “BOH Managers — {site}” if FOH/BOH split is strict
- Add bot as admin with permissions:
  - pin/unpin messages
  - delete its own messages
- Bot verifies:
  - it can post and edit messages
  - it can pin/unpin a test message

### Phase 2 — Connector auth and data pull
- Bot sends OAuth links or provider completes via admin console.
- Validate each connection with a “sample query” test.
- Start initial backfill:
  - OpenTable: last 90–180 days bookings
  - Toast: last 90–180 days sales (and labor hours if accessible)
  - Xero: 12 months GL + bills/invoices

### Phase 3 — Config capture (operator reality)
Capture minimal config to avoid drift:
- service windows (days/times)
- shift report mode (single vs FOH/BOH split)
- shift report module selection (max 7)
- action hub routing mapping for this tenant/site
- finance settings (VAT scheme; filing cadence; bank accounts)

### Phase 4 — Xero mapping & clarifications (provider-led)
- Deterministic: normalise suppliers/contacts, detect likely duplicates, propose mappings.
- LLM: only for “explain to human” summaries and low-confidence disambiguation.
- Clarification loop:
  1) ask provider admin first
  2) if still unknown, ask client admin/GM via Telegram with buttons

### Phase 5 — Dry run tests (sandbox)
Run scripted tests and confirm:
- shift report → follow-up bullets → candidates (cap/dedupe/overflow) → routed triage queues
- tagged message → DM confirm → task created with attachment evidence
- email forward → DM confirm → task with attachment evidence

### Phase 6 — Activation
- Mark tenant/site as LIVE
- Start scheduled jobs (Cadence prompts, digests, controller runs)

### Phase 7 — Ongoing changes (BAU onboarding)
- Add/remove staff roles
- add new sites
- adjust config knobs
All changes are:
- RBAC controlled
- audited
- validated against schemas

---

## 4) Telegram onboarding UX (what users see)

### 4.1 First-time user DM (“Hello” flow)
When a user starts the bot:
1) confirm their name
2) pick tenant (or via invite deep link)
3) pick site(s)
4) pick role (GM/Head Chef/Manager)
5) bot sends them invite links to relevant groups
6) bot confirms they joined

> Note: bots can’t reliably “add” users to groups; sending invite links is the practical v0.1 method.

### 4.2 Admin “Invite a new staff member”
Admin DM command:
- “Invite staff” → choose site + role → bot generates a **time-limited invite link** + onboarding instructions.

### 4.3 Remove staff
Admin marks user inactive:
- stops DMs, removes task assignment eligibility
- audit event recorded

---

## 5) Clarification UX pattern (reusable)
For any ambiguous mapping (supplier dedupe, account coding, etc.):
- Bot sends a DM card:
  - question
  - evidence (1–2 lines)
  - buttons (Yes/No/Not sure)
  - optional “Type answer” field
- Response writes a **MappingDecision** record and unblocks the workflow.

---

## 6) Data contracts (minimum tables)

### Onboarding tables
- `onboarding_tenants` (status, activation time)
- `onboarding_sites`
- `onboarding_connector_status` (per connector)
- `onboarding_runs` (step-by-step runs, pass/fail)
- `onboarding_clarification_requests` (question, who asked, who answered)

### Config storage
- `configs_tenant_versions` (pinned versions, validation results)
- `configs_site_versions`

### Mapping tables (finance-heavy)
- `xero_contact_normalisation`
- `xero_supplier_dedupe_map`
- `xero_account_mapping_rules`
- `invoice_line_category_map` (if used by controller)

---

## 7) Cost control (mandatory)
- LLM calls only when:
  - low-confidence disambiguation is required
  - or generating a short “explain to human” summary
- Token and spend per tenant logged.
- Hard caps per run:
  - max clarifications per mapping cycle
  - max LLM calls per onboarding step
- If caps exceeded:
  - create a single “Onboarding follow-ups” task for provider to handle manually.

---

## 8) Acceptance criteria (v0.1)
Onboarding is “done” when:
1) tenant_config and site_config validate
2) all required connectors show “healthy”
3) Telegram bot passes permission tests (pin/edit/DM)
4) at least one test shift report completes end-to-end
5) at least one tagged message and one email-to-task create a task with attachments
6) initial dashboards load with real data for the last 7 days

---

## 9) Open questions (to lock later)
- Should onboarding have a lightweight web admin console for provider, or Telegram-only in v0.1?
- How should we store OAuth tokens and rotate them (Secret Manager policy details)?
- Exact data backfill windows per connector (90 vs 180 vs 365 days).
- Whether to include baseline “before Hospo‑OS” estimate as onboarding input (optional).

---

*End of blueprint.*
