# Restaurant Analytics Dashboard Platform — Build Pack (v1.0)

This pack is written so an engineering team (or Codex working in “Ralph loops”) can build the full system without coming back for clarification.

It assumes:
- Target market: **casual + fine dining** (not QSR for phase 1).
- First connectors: **Toast (POS)**, **OpenTable (Reservations)**, **Xero (Finance)**.
- Preferred cloud: **GCP** (BigQuery-centric).
- Data freshness: **near-real-time only for (a) sales and (b) booked/seated covers**. Everything else can be daily.

---

## What’s inside

1. **Product + dashboard UX spec**
2. **Data sources + canonical model**
3. **GCP architecture (end-to-end)**
4. **Pipelines + refresh strategy**
5. **Security, reliability, observability**
6. **Frontend stack + performance approach**
7. **Customisation strategy (guardrails)**
8. **Connector specs** (Toast, OpenTable, Xero)
9. **GCP setup runbook (gcloud CLI)**
10. **Cost model + assumptions**
11. **Build backlog for parallel Ralph loops** (sub-agent plan)

---

## How to use this pack with parallel Ralph loops

### Recommended sub-agent split (parallelisable)

**Orchestrator agent (human/lead or “main agent”)**
- Owns the “contracts”: canonical schemas, API contracts, naming, and the definition of Done.
- Merges PRs and resolves cross-module conflicts.
- Runs integration tests + staging deploy.

**Sub-agent A — Infrastructure / GCP**
- Everything in `11_GCP_Setup_Runbook.md` plus IaC baseline.

**Sub-agent B — Auth + Multi-tenancy**
- User/org model, roles, login, session handling, API auth middleware.

**Sub-agent C — Data ingestion runtime**
- Connector runner framework, job scheduler integration, raw data landing, idempotency.

**Sub-agent D — Connectors**
- Toast connector
- OpenTable connector
- Xero connector

**Sub-agent E — Warehouse + transforms**
- BigQuery datasets/tables, Dataform/dbt project, canonical tables, aggregates.

**Sub-agent F — Metrics API**
- FastAPI service with stable metric endpoints, caching, tenant isolation.

**Sub-agent G — Frontend**
- Next.js app, design system, dashboard pages, charts, UX toggles.

**Sub-agent H — Observability + ops**
- Logging, monitoring, alerting, SLOs, runbooks, backup/replay.

### Key rule to make parallel work possible

All sub-agents must treat these as **contracts** (do not change without orchestrator approval):
- Table names + grains in `02_Data_Sources_and_Data_Model.md`
- Metric endpoint shapes in `13_Build_Backlog_Ralph_Loops.md` (API contract sections)
- Tenant isolation rules in `05_Security_Reliability_Observability.md`

---

## “Definition of Done” for this platform (phase 1)

A restaurant group can:
1. Connect **Toast + OpenTable + Xero**.
2. See dashboards:
   - Overview (today + trend)
   - Sales (items, channels, periods)
   - Reservations (booked, seated, no-shows, pacing)
   - Labour (cost %, cost/cover, SPLH)
   - Finance (headline cash + AP/AR summaries from Xero)
3. Data updates:
   - Sales + covers update every **15 minutes** during service
   - Everything else updates nightly
4. Platform non-negotiables:
   - Tenant isolation (no cross-tenant reads possible)
   - Fast loads (most dashboard calls **< 500ms API**; charts appear progressively)
   - Auditability (raw data stored + replayable)
   - Reliability (clear retries + dead-lettering for connectors)

---

## File index

- `01_Product_and_UX_Spec.md`
- `02_Data_Sources_and_Data_Model.md`
- `03_GCP_Architecture.md`
- `04_Data_Pipelines_and_Refresh_Strategy.md`
- `05_Security_Reliability_Observability.md`
- `06_Frontend_Tech_and_Performance.md`
- `07_Dashboard_Customisation_Guardrails.md`
- `08_Connector_Spec_Toast.md`
- `09_Connector_Spec_OpenTable.md`
- `10_Connector_Spec_Xero.md`
- `11_GCP_Setup_Runbook.md`
- `12_Cost_Model.md`
- `13_Build_Backlog_Ralph_Loops.md`

