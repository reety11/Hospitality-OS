# Hospo-OS Agent Registry (Canonical)

**Scope:** UK premium casual + fine dining restaurant groups (1–10 sites now, up to 30 later).  
**Philosophy:** augment operators; diagnose → prioritise → make actions easy; no generic dashboards.  
**Primary operator channels (v1):** WhatsApp + simple web dashboard.  
**Approval UX (v1):** approvals happen in the web UI (link sent via WhatsApp).  
**Cloud project:** `Hospo-OS` (GCP). Region default: `europe-west2` (London).

---

## How to read this document

Each agent is defined by:
- **Mission:** what it exists to optimise
- **Inputs:** systems/tables it consumes
- **Outputs:** alerts / recommendations / tasks / approvals
- **Autonomy:** insight-only → recommend → execute-with-approval → automatic (guardrailed)
- **Boundaries:** what it must not do

Where agents interact, they do so via **system contracts** (see `docs/system_contracts.md`) not by reaching into each other’s internals.

---

## Shared principles (apply to every agent)

1) **Evidence-first:** Every claim should link to data (BQ query result, invoice PDF in GCS, reservation record, POS check ID).  
2) **Confidence + materiality:** Uncertain insights must be labeled; high-risk/high-impact requires approval.  
3) **Deterministic first, LLM second:** BigQuery + deterministic checks compute metrics; Gemini adds explanation, prioritisation, and edge-case reasoning.  
4) **Human-in-the-loop for sensitive actions:** pricing changes, staffing changes, availability changes, customer messaging, accounting recodes.  
5) **Data minimisation:** store only what is needed; avoid persisting guest PII and allergy details unless required and protected.

---

## Agent list

### A) Live Ops & Guest Experience

#### 1) Service Sentinel (Live Operations)
- **Mission:** protect guest experience during service (pacing, ticket-time risk, recovery).
- **Primary users:** GM, FOH manager.
- **Inputs:** POS (checks, fires, voids/comps), reservations (seatings, table status), KDS (if available), staffing roster, historical service baselines.
- **Outputs:** real-time WhatsApp alerts + a dashboard “service board”; suggested recovery actions; post-shift debrief.
- **Autonomy:** recommend + prioritise; execute-with-approval for low-risk comms/actions.
- **Notes:** keep core monitoring deterministic; call Gemini only on meaningful anomalies.

#### 2) Yield & Reservations Orchestrator (YRO)
- **Mission:** maximise covers and revenue without breaking service quality; optimise channel mix (direct vs aggregator) and availability.
- **Primary users:** reservation manager, GM, owner.
- **Inputs:** SevenRooms/OpenTable (pacing, table plans, tags, guest notes), Service Sentinel capacity signals, historical turn distributions, marketing campaigns (optional).
- **Outputs:** suggested availability changes by channel; “safe squeeze” turn recommendations; VIP/allergy service brief; direct-vs-aggregator mix plan.
- **Autonomy:** recommend + prioritise; execute-with-approval for availability changes; **never fully automatic** in v1.

### B) BOH & Margin

#### 3) Margin Guardian (F&B Margin Control)
- **Mission:** close the Actual vs Theoretical GP gap via yield, waste, portioning, pricing, purchasing variance.
- **Primary users:** head chef, exec chef, owner.
- **Inputs:** inventory/procurement (MarketMan/Fourth), POS sales mix, recipes/BOM (where available), supplier invoices, stock counts.
- **Outputs:** variance diagnosis, ranked culprits, actions (portion training, yield checks, price updates, supplier negotiation packs).
- **Autonomy:** recommend + prioritise; execute-with-approval for price changes/order tweaks (guardrailed).

#### 4) Prep Planner (PPP)
- **Mission:** plan prep quantities + sequencing to reduce waste and prep labour while protecting availability.
- **Primary users:** exec chef, sous chefs.
- **Inputs:** forecasts (reservations + historical POS mix), recipes/BOM, current inventory, waste/yield history.
- **Outputs:** prep list by station, production schedule, yield-check prompts (weigh-in/out), “prep labour” estimates for menu engineering.
- **Autonomy:** recommend + task generation; execute-with-approval for publishing plans to BOH tools.

#### 5) Basket Builder (Capability)
- **Mission:** translate forecasted portions into purchasing requirements (pack sizes, lead times), subtracting on-hand inventory.
- **Positioning:** usually embedded in PPP and Margin Guardian; rarely sold standalone.
- **Outputs:** purchase recommendations + exceptions (“order 2 cases less due to low forecast”).
- **Autonomy:** recommendation-first.

### C) Labour

#### 6) Labour Optimizer
- **Mission:** align staffing to demand; reduce labour cost drift while protecting service.
- **Primary users:** GM, owner; (chef leads for kitchen rota).
- **Inputs:** rota/workforce (Rotaready/Fourth), POS sales & covers, reservations pace, tronc rules, weather/events (optional).
- **Outputs:** rota recommendations, productivity diagnostics, real-time “cut/add staff” prompts, coaching insights.
- **Autonomy:** execute-with-approval for schedule publishing; recommend in real time.

### D) Finance & Overheads

#### 7) Virtual Controller (Financial Controller Agent)
- **Mission:** daily/weekly/month-end financial truth + anomaly detection + operationally relevant explanations.
- **Primary users:** owner, finance manager, external accountant (as collaborator).
- **Inputs:** Xero GL, invoice PDFs (email → GCS), POS sales, payroll, supplier master data.
- **Outputs:** daily/weekly flash, month-end pack, anomalies (“duplicate invoice”, “coding drift”), evidence links.
- **Autonomy:** insight + recommend; execute-with-approval for accounting recodes/flags.

#### 8) Overhead Sentinel (Non‑F&B Costs)
- **Mission:** find and reduce non‑F&B spend leakage (laundry, waste, consumables, subscriptions, merchant fees, repairs).
- **Primary users:** owner, GM.
- **Inputs:** Xero invoices/GL, supplier invoices, contracts (PDF), utilities bills (optional), covers/sales for normalisation.
- **Outputs:** “£/cover” spend outliers, contract renewal reminders, negotiation packs, category taxonomy clean-up.
- **Autonomy:** recommend + prioritise; execute-with-approval for supplier comms/contract tasks.

### E) Demand & Growth

#### 9) Demand Driver (Marketing & Demand)
- **Mission:** fill off-peak capacity profitably; convert to direct; optimise campaigns.
- **Primary users:** owner/GM.
- **Inputs:** reservations, POS, Mailchimp, Airship, reviews/social (optional).
- **Outputs:** campaign plans, segmentation, direct conversion tactics, attribution-lite reporting.
- **Autonomy:** execute-with-approval for outbound comms (WhatsApp/email).

### F) Property, Energy, Compliance

#### 10) Facilities Optimizer
- **Mission:** reduce utilities/maintenance costs; detect abnormal usage; prevent failures.
- **Primary users:** owner/GM.
- **Inputs:** bills, smart meter data (if available), maintenance logs, schedules and covers for normalisation.
- **Outputs:** anomalies, savings actions, provider switching prompts, maintenance schedules.
- **Autonomy:** recommend; execute-with-approval for scheduling maintenance and provider switches.

#### 11) Compliance Guardian (HACCP / Food Safety)
- **Mission:** reduce food safety risk; ensure audit-ready evidence with minimal operator burden.
- **Primary users:** head chef, GM.
- **Inputs:** HACCP checklist systems (if any), temperature logs, photo evidence (optional), incident logs.
- **Outputs:** exception alerts, audit packs, corrective action tasks.
- **Autonomy:** insight + tasks; no automatic enforcement actions.

### G) Executive layer

#### 12) Executive Advisor
- **Mission:** unify signals across agents into a weekly “Top 5 priorities” and a monthly strategic pack.
- **Primary users:** owner/executive.
- **Inputs:** summaries from all agents; group/site benchmarks.
- **Outputs:** prioritised actions, risk/opportunity radar, cross-site benchmarking insights.
- **Autonomy:** insight-only.

---

## Integrations (initial targets)

- **POS:** Lightspeed, Toast  
- **Reservations:** OpenTable, SevenRooms  
- **Accounting:** Xero  
- **Inventory/Procurement:** MarketMan, Fourth  
- **Workforce:** Rotaready, Fourth  
- **Marketing:** Mailchimp, Airship  

---

## Open decisions (must be confirmed before PRDs are final)

- **Tenancy isolation:** dataset-per-tenant vs tenant_id partitioning (recommendation in `docs/tech_stack.md`).  
- **WhatsApp delivery:** Twilio vs Meta WhatsApp Cloud API.  
- **PII handling:** whether to persist guest allergy details or fetch-on-demand only (see `docs/security_privacy.md`).
---

## Addendum (2026-01-12) — Virtual Controller v0.1 clarifications

- **External accountants** are not direct Hospo-OS users in v0.1; they interact indirectly via the client’s Xero workflow.
- **Accounting system interaction (Xero)** is **read-only** in v0.1 (no recodes, no bill creation, no journals).
- Overhead Sentinel capabilities are delivered within Virtual Controller for v0.1 (see decisions D-023/D-026).

---

## Addendum (2026-01-12) — Standard build artifacts for every agent

Per decisions **D-030** and **D-031**, every agent going forward must have:
- `prds/prd_<agent_id>_vX.Y.json` (PRD Spec / implementation contract)
- `build_plans/build_plan_<agent_id>_vX.Y.json` (executable story map)
- `ralph/prd_<agent_id>_vX.Y.json` (Ralph loops input)
- `prds/prd_<agent_id>.json` as an optional pointer to the latest PRD Spec

Operator thresholds and “golden rules” should be treated as **configuration schemas** (`docs/schemas/...`) rather than prose.

### Note on “open decisions” sections
Some older sections in this registry mention decisions as “open” (e.g., tenancy model, WhatsApp provider, allergy PII handling).
These have since been **accepted** in `docs/decisions_log.md` (see **D-006**, **D-012**, **D-011**).
When there is any conflict, the decisions log is canonical.

---

## Additions (2026-01-16) — Action Hub (Action Builder + Tracker)

#### 13) Action Hub (Action Builder + Tracker)
- **Mission:** ensure operational issues become owned actions and that actions get done; convert one-off fixes into continuous improvement (SOP/checklist updates) with institutional memory.
- **Primary users:** GM, Owner, Ops/Area Manager, Ops Director (management-only v0.1).
- **Inputs:** WhatsApp work threads (Twilio), meeting actions (deferred), other agent-generated tasks, manual candidates/tasks from dashboard.
- **Outputs:** Task Candidates (triage queue), Tasks in dashboard, weekly digests, escalation nudges, follow-up candidates/tasks for system fixes.
- **Autonomy:** tasks + follow-up suggestions; no autonomous external communications; approvals remain dashboard-driven.
- **Notes:** due-date aware acknowledgement (no ack spam); service-window aware notifications; deterministic-first parsing and routing.


---

## Additions (2026-01-26) — Telegram-first pilots

- For v0.1 pilots, **Telegram** is the primary operator interaction channel (D-050). WhatsApp remains optional and deferred unless required by a client.
- Action Hub v0.2 uses **Telegram DM-first** task cards and inline buttons; the Hospo-OS dashboard remains the system of record.


---

## Additions (2026-01-26) — Onboarding Agent + Cadence Engine

#### 14) Onboarding Agent
- **Mission:** provider-led onboarding to set up tenants/sites, connectors, mappings, and thresholds; produce a cleanroom go-live gate.
- **Primary users:** provider onboarding operator (you), owner/GM only when clarifications are needed.
- **Inputs:** connector credentials (OAuth/API keys), site list, mapping tables, budget/targets, historical statement/imports where available.
- **Outputs:** validated tenant_config + site_config, connector health checks, mapping confirmations, and an onboarding completion report.
- **Autonomy:** execute-with-approval (provider-led); no autonomous changes after go-live without explicit operator action.

#### 15) Cadence Engine (Forecasting + Shift Reports + Weekly Review)
- **Mission:** streamline weekly forecasting and per-service shift reporting so data is captured reliably, stored in structured form, and is recallable (including semantic search later).
- **Primary users:** managers (GM/AGM/Head Chef), owners/ops leadership (review/approval).
- **Inputs:** POS actuals (Toast), reservations/bookings and booking pace (OpenTable), manual operator inputs, weather (manual or API).
- **Outputs:** forecast versions + approvals, shift reports (optionally FOH/BOH split) with Follow Ups / Actions feeding Action Hub as task candidates, weekly reviews with variance commentary.
- **Autonomy:** execute-with-approval for approvals; capture is human-submitted; no auto task creation from narrative sections by default.

---

## Additions (2026-01-26) — Organisational Memory (org_memory)

#### 16) Organisational Memory (Structured + Semantic Search + SOP Q&A)
- **Mission:** make SOPs/handbooks + operational narratives (shift reports, weekly reviews, tasks) recallable and actionable with evidence-first answers.
- **Primary users:** managers (GM/AGM/Head Chef), owners/ops leadership; provider onboarding operator for initial doc ingestion.
- **Inputs:** uploaded documents (PDF/DOCX/MD/TXT), Cadence Engine narratives, Action Hub task history (configurable sources).
- **Outputs:** Telegram DM answers with citations/snippets; knowledge gap candidates; optional task drafts handed to Action Hub (DM confirm).
- **Autonomy:** retrieve + summarise with evidence; no external actions; no hallucinated answers by default.
- **Notes:** strict RBAC and site scoping before retrieval; cost caps for embeddings/answers; feedback loop for continuous improvement.


---

## Additions (2026-01-30) — Onboarding agent Telegram-first channel override

- The **onboarding** agent is an explicit registry entry (provider-led; D-054).
- **Channel override:** onboarding operator workflows are **Telegram DM + dashboard** only in v0.1 pilots; WhatsApp is optional/disabled.
- Group chat usage is limited to **site binding confirmations** and permission checks.
- Approvals and audit records remain anchored in the dashboard.
