# Warehouse model (canonical)

This document defines the **canonical marts layer** tables that ingestion and
transformations must converge on.

Guidance:

- **One row = one grain** as specified below.
- **All marts tables include** `tenant_id` and `site_id` for isolation and
  filtering.
- Prefer `TIMESTAMPTZ` for timestamps.

---

## marts.fact_sales

**Grain**

- One row per check / receipt.

**Primary key**

- `tenant_id`, `site_id`, `check_id`

**Partitioning strategy**

- Partition by `business_date` (daily).
- Cluster by `site_id`.

**Required columns**

- `tenant_id` (STRING)
- `site_id` (STRING)
- `check_id` (STRING)
- `business_date` (DATE)
- `opened_at` (TIMESTAMPTZ)
- `closed_at` (TIMESTAMPTZ)
- `gross_sales` (NUMERIC)
- `net_sales` (NUMERIC)
- `tax` (NUMERIC)
- `tip` (NUMERIC)
- `service_charge` (NUMERIC)

---

## marts.fact_sales_item

**Grain**

- One row per sold line item per check.

**Primary key**

- `tenant_id`, `site_id`, `check_id`, `line_item_id`

**Partitioning strategy**

- Partition by `business_date` (daily).
- Cluster by `site_id`.

**Required columns**

- `tenant_id` (STRING)
- `site_id` (STRING)
- `check_id` (STRING)
- `line_item_id` (STRING)
- `business_date` (DATE)
- `menu_item_id` (STRING, nullable)
- `menu_item_name` (STRING)
- `qty` (NUMERIC)
- `gross_sales` (NUMERIC)
- `net_sales` (NUMERIC)

---

## marts.fact_reservation

**Grain**

- One row per reservation / booking.

**Primary key**

- `tenant_id`, `site_id`, `reservation_id`

**Partitioning strategy**

- Partition by `scheduled_date` (daily).
- Cluster by `site_id`.

**Required columns**

- `tenant_id` (STRING)
- `site_id` (STRING)
- `reservation_id` (STRING)
- `scheduled_at` (TIMESTAMPTZ)
- `scheduled_date` (DATE)
- `booked_at` (TIMESTAMPTZ, nullable)
- `party_size` (INTEGER)
- `status` (STRING)

---

## marts.fact_invoice

**Grain**

- One row per invoice.

**Primary key**

- `tenant_id`, `invoice_id`

**Partitioning strategy**

- Partition by `invoice_date` (daily).
- Cluster by `tenant_id`.

**Required columns**

- `tenant_id` (STRING)
- `site_id` (STRING, nullable)
- `invoice_id` (STRING)
- `invoice_date` (DATE)
- `due_date` (DATE, nullable)
- `contact_name` (STRING)
- `currency` (STRING)
- `total` (NUMERIC)
- `status` (STRING)

---

## marts.dim_site

**Grain**

- One row per site.

**Primary key**

- `tenant_id`, `site_id`

**Partitioning strategy**

- Not partitioned.

**Required columns**

- `tenant_id` (STRING)
- `site_id` (STRING)
- `site_name` (STRING)
- `timezone` (STRING, IANA name)
- `created_at` (TIMESTAMPTZ)
- `updated_at` (TIMESTAMPTZ)

---

## marts.dim_menu_item

**Grain**

- One row per menu item per site.

**Primary key**

- `tenant_id`, `site_id`, `menu_item_id`

**Partitioning strategy**

- Not partitioned.

**Required columns**

- `tenant_id` (STRING)
- `site_id` (STRING)
- `menu_item_id` (STRING)
- `menu_item_name` (STRING)
- `category` (STRING, nullable)
- `is_active` (BOOLEAN)
- `created_at` (TIMESTAMPTZ, nullable)
- `updated_at` (TIMESTAMPTZ, nullable)

