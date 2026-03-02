# PRD 03 — App Plane: Dashboard API + Next.js UI (Production-Ready MVP++)

## Objective
Deliver a complete, usable dashboard product:
- Secure multi-tenant API endpoints backed by BigQuery marts
- A fast, clean Next.js UI with low cognitive load and high signal
- “Metric switches” + “breakdown toggles” for key visualisations (without hurting performance)
- A seeded demo tenant so we can show the product to clients without vendor credentials

## Constraints
- Toast/OpenTable credentials are not available yet → UI must work from seeded fixture data.
- Xero can be connected once OAuth app credentials exist; until then, finance UI can be built against empty data and/or fixtures.
- Must be production-ready in structure: auth boundary, tenant isolation, rate limiting, logs, tests.

## Notes on toggles (your request)
We implement toggles only where:
- The underlying query is backed by a pre-aggregated or constrained table
- The toggle maps to a **finite** set of allowed dimensions/metrics
- The API explicitly validates toggle inputs (no free-form SQL)

## User stories
See `prds_json/03_app_web.prd.json`.
