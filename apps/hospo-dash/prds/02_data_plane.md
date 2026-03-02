# PRD 02 — Data Plane: Ingestion + BigQuery + dbt (Toast + OpenTable + Xero)

## Objective
Build the full data plane for dashboards:
- Ingestion framework with connector interface
- Raw payload capture (GCS) + raw BigQuery tables
- dbt transformations into canonical marts + pre-aggregations
- A dev “fixture mode” so we can build end-to-end without Toast/OpenTable credentials
- A “live-ish” path for **sales** and **booked covers** (15-minute buckets)

## Constraints
- **No Toast/OpenTable credentials** yet → must support fixture mode.
- Xero can be tested against a demo company once OAuth credentials exist.
- Multi-tenant isolation must be enforced in the data model (tenant_id everywhere in marts).

## Default freshness
- Intraday: refresh today’s sales + booked covers every 15 minutes.
- Nightly: backfill window (default 7 days for POS/res, 30 days for finance).

## User stories
See `prds_json/02_data_plane.prd.json`.
