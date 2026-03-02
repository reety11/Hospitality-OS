# 02 — Data Sources and Canonical Data Model (Phase 1)

This document does two things:
1) classifies data sources (what’s critical vs optional),
2) defines the canonical data model we will build in BigQuery.

---

## 1) Data source map (domains)

### 1.1 Operational domain
Critical (for day-to-day restaurant control):
- **POS** (sales, items, payments, discounts, refunds)
- **Reservations / table management** (bookings, seated, no-show, turn-time)
- **Labour time clock / shifts** (hours, roles) — sometimes within POS, sometimes separate
- **Menu / item master** (names, categories, pricing, modifiers)

Important but phase 2 (not required for MVP dashboards):
- Inventory management + recipe system (theoretical vs actual)
- Purchasing systems (order → delivery → invoice matching)
- Delivery aggregators (Deliveroo, Uber Eats, Just Eat) if delivery is meaningful
- Kitchen display system / production timing (useful for speed-of-service analytics)

### 1.2 Financial domain
Critical for finance visibility:
- **Accounting (Xero / QuickBooks)** — bills, invoices, chart of accounts, payments
- Bank feed / bank balances (usually via accounting platform)
- Card settlement feed (can be via POS or payment processor; often reconciled in accounting)

Nice to have later:
- Payroll system (if not in accounting)
- Expense management tools (e.g., Pleo)

### 1.3 People domain
Critical later (not required for MVP dashboards):
- Rota / scheduling tools (7shifts, Planday, Rotaready, etc.)
- HRIS
- ATS (hiring)

### 1.4 Marketing domain
Phase 2+ (not MVP-critical unless you’re selling a marketing story):
- CRM / email (e.g., Mailchimp, SevenRooms marketing, etc.)
- Paid ads (Google Ads, Meta)
- Website analytics (GA4)
- Social media metrics

### 1.5 Customer experience domain
Useful, but can be staged:
- Google Reviews
- Reservation platform reviews
- NPS / feedback tools (if installed)

---

## 2) What’s missing from the original list (critical candidates)

These are common, high-value sources in UK casual/fine dining:

1. **Delivery aggregators** (only if delivery/takeaway is significant):
   - Deliveroo / Uber Eats / Just Eat
   - Why: sales mix + operational load + fees; POS often doesn’t capture full economics.

2. **Payment processor / settlement** (Stripe, Adyen, Worldpay, etc.) (optional)
   - Why: reconcile cash, chargebacks, tips; sometimes POS totals ≠ bank deposits.

3. **Gift cards / vouchers**
   - Often a separate provider. Important for cash and liability.

4. **Table management beyond reservations** (if not OpenTable)
   - Walk-in waitlist + table status can be separate from “reservation” feed.

**Decision:** Phase 1 ignores (1–4) unless a specific launch customer needs them.

---

## 3) What’s non-critical and can be excluded early

These can be expensive distractions before core dashboards work:
- Social media metrics
- ATS / hiring
- Ad platforms
- Website analytics

**Decision:** Do not build these in phase 1. Keep the data model extensible.

---

## 4) Canonical modelling approach (BigQuery)

### 4.1 Storage layers (must exist)
We use a standard warehouse pattern:

1) **RAW layer (immutable)**
- Store vendor payloads “as received” in GCS.
- Load into BigQuery raw tables with minimal transformation.
- Purpose: replay, auditing, debugging.

2) **STAGING layer (typed + flattened)**
- Parse raw JSON into typed columns (TIMESTAMP/DATE/NUMERIC).
- Apply basic cleaning (null handling, standard time zones).

3) **CANONICAL layer (vendor-agnostic)**
- Vendor-specific quirks are normalised into a stable schema.

4) **AGGREGATES layer (fast dashboards)**
- Pre-aggregated tables that power the UI.

### 4.2 Monetary representation (explicit decision)
All canonical money values are stored as:
- `amount_minor` INT64  (e.g., pennies)
- `currency_code` STRING (e.g., “GBP”)
- `currency_minor_unit` INT64 (usually 100)

Reason: avoids float rounding; supports multi-currency groups later.

---

## 5) Multi-tenant keys and entity model

### 5.1 Tenant entities
- **org**: the customer account (restaurant group or single operator)
- **location**: a restaurant site within an org

Identifiers:
- `org_id` STRING (UUID)
- `location_id` STRING (UUID)
- `vendor_location_id` STRING (e.g., Toast restaurant external ID, OpenTable rid)

### 5.2 User roles (for access control)
- OWNER
- GM
- OPS_MANAGER
- FINANCE

(Authorisation is enforced in the API layer; BigQuery is never directly exposed to clients.)

---

## 6) BigQuery table schemas (phase 1 minimum)

### 6.1 Dimensions

#### `dim_org`
- org_id STRING (PK)
- org_name STRING
- created_at TIMESTAMP
- status STRING (ACTIVE|SUSPENDED)

#### `dim_location`
- location_id STRING (PK)
- org_id STRING (FK)
- location_name STRING
- timezone STRING (IANA, e.g., “Europe/London”)
- currency_code STRING
- open_date DATE (nullable)
- created_at TIMESTAMP

#### `dim_date`
Standard calendar table:
- date DATE (PK)
- week_start DATE
- month_start DATE
- day_of_week INT64 (1=Mon..7=Sun)
- is_weekend BOOL

#### `dim_menu_item`
- org_id STRING
- location_id STRING
- vendor STRING (“toast”)
- vendor_item_id STRING
- item_name STRING
- menu_category STRING
- is_active BOOL
- first_seen_at TIMESTAMP
- last_seen_at TIMESTAMP

Primary key: (org_id, location_id, vendor, vendor_item_id)

#### `dim_employee`
- org_id STRING
- location_id STRING
- vendor STRING (“toast”)
- vendor_employee_id STRING
- employee_name STRING
- job_role STRING (nullable)
- is_active BOOL

---

### 6.2 Facts — POS (Toast)

#### `fact_pos_order`
Grain: **one order** (Toast order GUID)
- org_id
- location_id
- vendor STRING (“toast”)
- vendor_order_id STRING (Toast GUID)
- business_date DATE (restaurant business date)
- opened_at TIMESTAMP (local converted to UTC in storage)
- closed_at TIMESTAMP (nullable)
- order_source STRING (dine_in / takeout / delivery / other; derived)
- net_sales_minor INT64
- tax_minor INT64
- tip_minor INT64
- gross_total_minor INT64
- voided BOOL
- last_modified_at TIMESTAMP (vendor lastModified)
- raw_gcs_uri STRING (pointer to raw payload)

Primary key: (org_id, location_id, vendor, vendor_order_id)

#### `fact_pos_check_line`
Grain: **one item selection / line item**
- org_id
- location_id
- vendor
- vendor_order_id
- vendor_check_id STRING
- vendor_line_id STRING
- business_date DATE
- item_id STRING (maps to dim_menu_item.vendor_item_id)
- item_name STRING (denormalised for safety)
- menu_category STRING (denormalised)
- quantity NUMERIC (supports fractional if needed)
- net_sales_minor INT64 (after discounts for that line)
- gross_sales_minor INT64 (before discounts)
- discounts_minor INT64
- voided BOOL
- created_at TIMESTAMP
- last_modified_at TIMESTAMP

Primary key: (org_id, location_id, vendor, vendor_line_id)

#### `fact_pos_payment`
Grain: **one payment**
- org_id
- location_id
- vendor
- vendor_payment_id STRING
- vendor_order_id STRING
- payment_type STRING (card/cash/other)
- amount_minor INT64
- tip_minor INT64
- created_at TIMESTAMP

---

### 6.3 Facts — Reservations (OpenTable)

#### `fact_reservation`
Grain: **one reservation id** (globally unique)
- org_id
- location_id
- vendor STRING (“opentable”)
- reservation_id STRING
- confirmation_id STRING (nullable)
- rid INT64 (OpenTable restaurant id)
- state STRING (Confirmed/Seated/Done/NoShow/Cancelled/etc.)
- scheduled_time_local TIMESTAMP
- scheduled_time_utc TIMESTAMP
- party_size INT64
- created_at_local TIMESTAMP
- updated_at_utc TIMESTAMP
- seated_time_local TIMESTAMP (nullable)
- done_time_local TIMESTAMP (nullable)
- origin STRING (Phone/Web/Walk-in/etc.)
- table_numbers ARRAY<STRING> (nullable)

POS linkage (from OpenTable `pos_data`):
- pos_check_id STRING (nullable)
- pos_subtotal_minor INT64 (nullable)
- pos_tax_minor INT64 (nullable)
- pos_tip_minor INT64 (nullable)
- pos_total_spend_minor INT64 (nullable)
- currency_code STRING (nullable)
- currency_denominator INT64 (nullable)

Primary key: (org_id, location_id, vendor, reservation_id)

---

### 6.4 Facts — Finance (Xero)

#### `fact_finance_invoice`
Grain: **one invoice/bill**
- org_id
- vendor STRING (“xero”)
- xero_tenant_id STRING
- invoice_id STRING
- invoice_number STRING (nullable)
- type STRING (ACCPAY|ACCREC)
- status STRING (DRAFT|AUTHORISED|PAID|VOIDED etc)
- contact_id STRING
- contact_name STRING
- issue_date DATE
- due_date DATE (nullable)
- currency_code STRING
- total_minor INT64
- amount_due_minor INT64
- amount_paid_minor INT64
- updated_at_utc TIMESTAMP
- raw_gcs_uri STRING

Primary key: (org_id, vendor, xero_tenant_id, invoice_id)

#### `fact_finance_invoice_line`
Grain: **one invoice line item**
- org_id
- vendor
- xero_tenant_id
- invoice_id
- line_id STRING
- description STRING
- quantity NUMERIC
- unit_amount_minor INT64
- account_code STRING (nullable)
- tax_type STRING (nullable)
- line_amount_minor INT64

Primary key: (org_id, vendor, xero_tenant_id, line_id)

---

## 7) Aggregates (to power fast dashboards)

### 7.1 `agg_sales_daily`
Grain: org_id, location_id, business_date
- net_sales_minor
- covers INT64 (from Toast if available; else from reservations seated)
- checks INT64
- avg_check_minor (derived)
- last_refreshed_at TIMESTAMP

### 7.2 `agg_sales_intraday_15m`
Grain: org_id, location_id, business_date, slot_start_utc (15-min)
- net_sales_minor
- covers INT64
- checks INT64

### 7.3 `agg_top_items_period`
Grain: org_id, location_id, period_start_date, period_end_date, item_id
- revenue_minor
- quantity
- rank_by_revenue INT64
- rank_by_quantity INT64

We only store for common ranges (today, last 7, last 28, MTD) to keep it small.

### 7.4 `agg_reservations_intraday_15m`
Grain: org_id, location_id, business_date, slot_start_local (15-min)
- booked_covers
- seated_covers
- cancelled_covers
- no_show_covers

---

## 8) Data quality rules (must be implemented)

### 8.1 Missing data
- If a connector is not enabled, the dashboard shows “Connect X to see this”.
- If a metric is partially available, show:
  - value + “partial” badge, or
  - do not show metric (prefer omission over misleading).

### 8.2 Late edits / restatements
- Toast orders can be modified after the day ends.
- We will re-sync the **last 7 days nightly** (configurable) and MERGE updates.

### 8.3 Idempotency
- All loads use vendor IDs as primary keys.
- Warehouse writes use MERGE (upsert) not append-only (except RAW).

