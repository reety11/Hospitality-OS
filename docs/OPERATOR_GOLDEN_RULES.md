# OPERATOR_GOLDEN_RULES — Financial Controller (v1 defaults)

These are defaults. Onboarding should calibrate per site and get explicit operator approval.

## Materiality / alerting defaults
- Always alert if a single invoice line item is >= £250 and is categorised as any of:
  - Repairs & maintenance
  - Subscriptions/software
  - Merchant fees
  - Utilities
- Always alert if a new recurring charge is detected (any amount).
- Always alert if possible duplicate invoice detected.
- Alert if overhead category spend per cover deviates by:
  - >= 20% vs trailing 8-week baseline AND impact >= £150 in the period, OR
  - >= 2 standard deviations vs baseline AND impact >= £250

## Categorisation & approvals
- Any invoice line with confidence < 0.70 requires human review.
- Any line that might be Capex (keywords: 'equipment', 'oven', 'fridge', 'dishwasher', 'installation') requires review regardless of confidence.

## Data truth hierarchy
- Source PDFs in GCS are the source of truth for vendor invoicing detail.
- BigQuery extracted lines are derived; track extraction confidence and keep evidence links.
- Xero remains the accounting system of record; Hospo-OS must not overwrite without explicit approval.

## Daily/weekly/monthly controller cadence
- Daily: detect new invoices, classify, flag anomalies, produce "today's risks".
- Weekly: top variances, recurring charges, category trend commentary.
- Month-end: driver analysis; produce controller pack and list of accounting follow-ups.


## VAT & cashflow defaults
- VAT is treated at the tenant/legal-entity level (not per site), but reports may allocate VAT drivers by site for operational visibility.
- Always surface the *next VAT due date* and *current period net VAT position* in the daily flash (liability or repayment).
- Early-warning reminders:
  - Reminder: when within 21 days of the due date.
  - High priority: when within 7 days of the due date.
  - Critical: when within 2 days of the due date.
- Cash risk alerts:
  - Alert if projected cash (bank balance +/- near-term inflows/outflows) would go below the configured minimum buffer after the VAT payment.
  - Alert if recommended VAT reserve (net VAT accrued to date) exceeds the amount set aside by >= £500 or >= 20% (whichever is greater).
- VAT mismatch alerts:
  - If an “authoritative” VAT snapshot (e.g., from Xero VAT report) differs from the computed estimate by >= max(£250, 10%),
    create an investigation task (“VAT mismatch — check coding / missing invoices / sales days”).
- Guardrail language:
  - Do not provide tax advice; recommend “check with accountant” for treatment questions (e.g., service charge, mixed supplies).
  - Do not submit VAT returns or initiate payments automatically; approval always required.

---

## Addendum (2026-01-12) — Canonical defaults now live in config schemas

This document was originally written as prose defaults for the **Virtual Controller**.

As of decisions **D-031** and **D-026**, the **canonical numeric defaults** for thresholds and policies must come from:
- `docs/schemas/tenant_config.schema.json`
- `docs/schemas/site_config.schema.json`

**Implementation note:** if there is any mismatch between this prose and the schemas, the schemas win.

This file remains useful for explaining intent and operator logic, but it should not be treated as the authoritative configuration source.
