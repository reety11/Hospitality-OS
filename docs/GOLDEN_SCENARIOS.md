# GOLDEN_SCENARIOS — Financial Controller (MVP → production-candidate)

These scenarios must be supported end-to-end (using fixtures in tests) before calling the agent "client-ready".

## GS-FC-01: Ingest invoice via inbound email
Given an inbound email webhook payload with a PDF attachment,
When the webhook endpoint is called,
Then the PDF is stored in GCS under the correct tenant/site prefix,
And an ingest event is written to BigQuery with a stable idempotency key.

## GS-FC-02: Extract invoice to structured lines
Given an invoice PDF fixture,
When the extraction pipeline runs,
Then it produces InvoiceHeader + InvoiceLines with VAT fields,
And stores them in BigQuery with evidence links to the PDF.

## GS-FC-03: Categorise invoice lines with confidence
Given extracted invoice lines,
When categorisation runs,
Then lines are assigned to a canonical overhead taxonomy with confidence scores,
And low-confidence lines create review tasks.

## GS-FC-04: Detect duplicates and recurring charges
Given a dataset with historical invoices,
When a new invoice arrives,
Then duplicates are flagged with evidence,
And new recurring charges are detected and highlighted.

## GS-FC-05: Overhead anomaly normalised by covers
Given covers-by-day data and overhead invoices,
When anomaly detection runs,
Then it flags spikes per cover with impact estimates and recommended checks.

## GS-FC-06: Daily + weekly controller output
Given current period data,
When report generation runs,
Then it generates a concise summary (WhatsApp format) plus a structured dashboard payload.

## GS-FC-07: Approval workflow
Given a low-confidence categorisation,
When a user approves a corrected category in the dashboard,
Then the override is stored,
And future similar lines are categorised with higher confidence (learning).



## GS-FC-08: VAT position appears in daily flash
Given sales summaries and purchase invoices within an open VAT period,
When the daily flash is generated,
Then it includes the VAT period, due date, net VAT-to-date (liability or repayment),
And a suggested reserve amount with a confidence score.

## GS-FC-09: VAT cashflow risk alert
Given a VAT payment due within 7 days and projected bank balance below buffer after payment,
When cashflow risk detection runs,
Then it generates a high-priority alert with recommended actions (ringfence reserve, chase receivables, defer non-urgent spend),
And includes evidence links (VAT snapshot, due date source).

## GS-FC-10: VAT mismatch investigation
Given an “authoritative” VAT position snapshot (e.g., from Xero) and an independent computed estimate,
When the mismatch check runs,
Then it flags material discrepancies and creates an investigation task with ranked likely causes
(missing invoices, mis-coded VAT rates, missing sales days, duplicate invoices).

---

## Addendum (2026-01-12) — Agent-specific golden scenarios

This file was originally written for the **Virtual Controller**.

For any new agent, create a separate file:
- `docs/GOLDEN_SCENARIOS_<AGENT_ID>.md`

Do not assume these controller scenarios cover other domains (margin, labour, reservations, etc.).
