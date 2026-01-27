# Virtual Controller v0.1 — Supporting Build Notes (human-readable)

This file mirrors the implementation PRD (`prds/prd_virtual_controller_v0.1.json`) in a more operator-friendly format.
It is **not** the canonical contract; the JSON PRD is the source of truth for build loops.

---

## Trigger Matrix

### Event triggers (Pub/Sub topic: `hospo-events`)
| Event type | Producer | Consumer workflow | Notes |
|---|---|---|---|
| `invoice.received` | EmailIngestConnector / ManualUpload | WF-DOC-PROCESS | Raw docs stored; processing scheduled-window |
| `invoice.processed` | Virtual Controller | (optional downstream) | Used for follow-on checks |
| `supplier_statement.processed` | Virtual Controller | WF-STATEMENT-RECONCILE | Statement invoice list extracted |
| `grn.discrepancy.detected` | InventoryConnector | WF-GRN-DISCREPANCY | Under-delivery tasks |
| `vat.period.updated` | XeroConnector / Admin | WF-VAT-REMINDERS | VAT config/snapshot updates |

### Scheduled triggers (Cloud Scheduler)
| Schedule ID | Cron (default) | Purpose |
|---|---|---|
| `invoice.processing.window` | `0 */6 * * *` | Process new documents within 24 hours (batch-friendly) |
| `daily.flash.finance` | `0 7 * * *` | Daily flash pack |
| `weekly.pack.finance` | `0 7 * * MON` | Weekly overhead + recurring charge watchlist |
| `daily.invoice.coverage.check` | `0 9 * * *` | Supplier cadence / missing invoice checks |
| `vat.reminders` | `0 9 * * *` | VAT due date reminders + buffer risk |
| `month_end.close.finance` | `0 8 1 * *` | Month-end rollups |

### Manual triggers (Dashboard)
- **Process selected document now** (Owner/Finance)
- **Reprocess last 7 days** (Owner/Finance)
- **Run weekly pack now** (Owner)

---

## Alerting & Escalation Policy (Virtual Controller)

### Severity definitions
- **P0 (Immediate):** VAT due within 2 days *and* buffer risk; urgent cash risk requiring action now.
- **P1 (Same-day):** missing invoices on statement; new/changed recurring charge; suspected duplicate invoice; GRN under-delivery.
- **P2 (Digest):** weekly overhead outlier watchlist; missing supplier cadence.
- **P3 (Info):** ingestion/extraction system failures (dashboard, unless persistent).

### Quiet hours (default)
- **22:00–08:00 Europe/London** (tenant override supported)

### During-service rules (default)
- Send **P0** during service.
- Queue **P2/P3** until after service.
- Allow selected **P1** categories during service (configurable):
  - `grn.under_delivery`
  - `invoice.missing_from_statement` (optional; can be queued)

### Default routing
- **Owner:** P0/P1 finance risks, recurring charges above % threshold, VAT/cash buffer.
- **GM:** P1/P2 site issues (missing invoices, overhead anomalies, GRN discrepancy).
- **Finance:** P1/P2 review + overrides.
- **Head Chef:** not primary in v0.1.

---

## State & Memory Plan (to prevent “forgetting”)

Must persist:
- raw documents and raw inbound payloads (GCS)
- structured extractions + validation results (BQ)
- statement references and reconciliation status (BQ)
- all tasks/alerts with evidence bundles (BQ)
- audit log (immutable)
- agent run records with token usage/cost
- versioned tenant/site config used for each run

Idempotency keys:
- ingest: tenant + source_record_id + attachment_sha256
- document processing: tenant + document_id + processor_version
- statement reconcile: tenant + statement_doc_id + invoice_number
- weekly overhead: tenant + site + week_start + rule_version
- VAT reminder: tenant + vat_period_id + check_date
- GRN discrepancy: tenant + delivery_id + item_key

---

## Tool/Connector Contract Plan (no implementation)

### Connectors (inputs → outputs)
- **EmailIngestConnector**
  - In: inbound provider webhook payload
  - Out: GCS raw email + attachments; BQ `invoice_ingest_events`, `invoice_documents`; emit `invoice.received`
- **ManualUploadConnector**
  - In: uploaded files
  - Out: same as above; emit `invoice.received`
- **Invoice/Statement Processor**
  - In: `invoice_documents` pending rows
  - Out: `invoice_headers`, `invoice_lines`, `supplier_statement_refs`; emit `invoice.processed` / `supplier_statement.processed`
- **XeroConnector (read-only v0.1)**
  - In: Xero OAuth token
  - Out: `bank_balance_snapshots`, `vat_snapshots` (and optional ledger snapshots)
- **POS Connector**
  - Out: `sales_daily`
- **Reservations/POS Covers Connector**
  - Out: `covers_daily`
- **Inventory Connector (optional)**
  - Out: `grn_discrepancies`; emit `grn.discrepancy.detected`

---

## Test Plan

### Golden scenario tests (fixture-driven)
- GS-VC-01 ingest invoice email → stored evidence + event emitted
- GS-VC-02 extract invoice lines → validated header/lines persisted
- GS-VC-03 statement parse → missing invoices tasks to GM
- GS-VC-04 GRN discrepancy → immediate GM task and tracking
- GS-VC-05 overhead anomaly detection → correct alerts + low-confidence behaviour when coverage incomplete
- GS-VC-06 VAT reminders/buffer risk → P0/P1 alerts with evidence

### Contract tests
- event envelope schema validation
- BQ schema validation for required columns
- RBAC tests (GM vs Finance PDF access)
- idempotency tests (duplicate webhook)

### Cleanroom validation gate
- Fresh environment install + validate
- No live credentials required
- Typecheck + tests pass
