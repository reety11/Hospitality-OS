# 08 — Connector Spec: Toast (POS)

This connector ingests:
- sales orders + check line items (for sales dashboards)
- menu metadata (for item/category names)
- labour time entries (for labour dashboards)

Source: Toast OpenAPI YAML files included by you (orders, menus, labour, restaurants, partners, auth).

---

## 1) Credentials and configuration

### 1.1 Required credentials (stored in Secret Manager)
- `TOAST_CLIENT_ID`
- `TOAST_CLIENT_SECRET`
- `TOAST_API_BASE_URL` (default: production Toast API host)

### 1.2 Per-location configuration (stored in Firestore)
For each `location_id`, store:
- `toast_restaurant_guid` (UUID) — used as the **Toast-Restaurant-External-ID** header value.

If you have a Toast management group, you can discover restaurant GUIDs via:
- `GET /partners/v1/connectedRestaurants`

---

## 2) Authentication flow

### 2.1 Get access token
Endpoint:
- `POST /authentication/v1/authentication/login`

Body:
```json
{
  "clientId": "<TOAST_CLIENT_ID>",
  "clientSecret": "<TOAST_CLIENT_SECRET>",
  "userAccessType": "TOAST_MACHINE_CLIENT"
}
```

Response:
- `accessToken` (JWT)
- `expiresIn` (seconds, typically 86400)

### 2.2 Use token
Every API request includes:
- `Authorization: Bearer <accessToken>`
- `Toast-Restaurant-External-ID: <toast_restaurant_guid>`

---

## 3) Data resources and endpoints to call

### 3.1 Restaurant metadata (timezone, closeout hour)
Why:
- to compute business_date cutoffs correctly
- to show restaurant name and currency

Endpoint:
- `GET /restaurants/v1/restaurants/{restaurantGUID}`

Key fields:
- `general.timeZone`
- `general.closeoutHour`
- `general.currencyCode`
- `general.name`

### 3.2 Orders (sales)
Endpoint (preferred for incremental + pagination):
- `GET /orders/v2/ordersBulk`

Parameters:
- `startDate` (inclusive, ISO-8601 with timezone offset)
- `endDate` (exclusive)
- `pageSize` (max 100)
- `page` (int)

Incremental field:
- `Order.modifiedDate` (ISO-8601)

Important fields we ingest:
- order:
  - guid (vendor_order_id)
  - businessDate (yyyyMMdd)
  - openedDate / createdDate / paidDate / closedDate
  - source (In Store / Online / etc.)
  - diningOption (dine-in / takeout / delivery)
  - numberOfGuests (covers, when present)
  - voided
  - server (employee)
- checks:
  - guid (vendor_check_id)
  - amount (net excl tax/tip)
  - taxAmount
  - totalAmount
  - selections (line items)
  - appliedDiscounts
  - payments

Line items:
- selection.guid (vendor_line_id)
- selection.item (ExternalReference to menu item)
- selection.quantity
- selection.price (if present)

### 3.3 Menu metadata
Endpoint:
- `GET /menus/v3/menus`

We ingest:
- menu item id
- item name
- category groupings if present
- modifier groups (optional)

### 3.4 Labour (hours/cost)
Endpoints:
- `GET /labor/v1/timeEntries` (preferred for clocked time)
- Optionally:
  - `GET /labor/v1/employees`
  - `GET /labor/v1/jobs`

We ingest:
- employee id, name
- job role
- time entry start/end
- pay rate if available (may be restricted)

---

## 4) Incremental sync algorithm (must be implemented)

### 4.1 Cursor storage
Firestore doc:
- `integrations/{org_id}/toast/{location_id}`:
  - `orders_cursor_utc` (TIMESTAMP)
  - `menus_cursor_utc`
  - `labor_cursor_utc`

### 4.2 Intraday sync (every 15 minutes)
For each location:
1. `cursor_start = orders_cursor_utc - 30 minutes`
2. `cursor_end = now_utc`
3. Call ordersBulk with those dates
4. Paginate until empty page
5. Write RAW and MERGE into canonical
6. Set `orders_cursor_utc = cursor_end`

### 4.3 Nightly sync (last 7 days)
1. `cursor_start = now_utc - 7 days`
2. `cursor_end = now_utc`
3. Same process; this catches late edits.

---

## 5) Data mapping rules (RAW → canonical)

### 5.1 Business date
Use Toast `businessDate` (yyyyMMdd) as canonical `business_date`.
Do not compute it yourself unless missing.

### 5.2 Money conversion
Toast amounts are floats (double).
Canonical model uses minor units INT64.

Conversion rule:
- `minor = round(amount_major * currency_minor_unit)`
- For GBP, currency_minor_unit = 100

Store both:
- `amount_major` in STAGING as NUMERIC
- `amount_minor` in CANONICAL

### 5.3 Covers (guest count)
Preferred source:
- `Order.numberOfGuests`

If missing:
- do not guess from reservations (keep separate)
- aggregate covers can fall back to OpenTable seated covers for that day (documented in metric definitions)

---

## 6) Rate limits and resilience

- Implement exponential backoff on 429/5xx
- Maximum concurrency per org: 3 locations at once (default)
- If auth fails (401):
  - refresh token (re-login) once
  - if still failing: mark integration “needs reconnect”

---

## 7) Testing strategy for the connector

Minimum tests:
- unit test: cursor overlap does not duplicate canonical rows (MERGE key correctness)
- integration test (sandbox if available):
  - fetch last 1 day orders
  - validate at least one order loads into `fact_pos_order`
- money conversion test (rounding correctness)

