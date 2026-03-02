# 09 — Connector Spec: OpenTable (Reservations)

This connector ingests reservation and service data to power:
- booked covers (today and forward)
- seated/done timing (turn time)
- cancellations and no-shows
- pacing heatmaps
- reservation ↔ POS spend linkage via `pos_data` when available

Source: your attached Postman collection.

---

## 1) Credentials and configuration

### 1.1 Required credentials (Secret Manager)
- `OPENTABLE_CLIENT_ID`
- `OPENTABLE_CLIENT_SECRET`
- `OPENTABLE_OAUTH_URL` (base for token endpoint)
- `OPENTABLE_API_BASE_URL` (base for API, default `https://platform.opentable.com`)

### 1.2 Per-location configuration (Firestore)
For each `location_id`:
- `opentable_rid` (integer restaurant id)

---

## 2) Authentication flow

### 2.1 Get access token (client credentials)
Request:
- `GET {oauth-url}/api/v2/oauth/token?grant_type=client_credentials`

Headers:
- `Authorization: Basic <base64(client_id:client_secret)>`
- `Content-Type: application/json`

Response:
- `access_token`
- `expires_in`

Store token in memory for the job run (do not store long-term unless required).

### 2.2 Use token
API calls include:
- `Authorization: Bearer <access_token>`

---

## 3) Reservations endpoint

### 3.1 List reservations
Endpoint:
- `GET /sync/v2/reservations`

Required query param:
- `rid=<opentable_rid>`

Incremental query params (we will use):
- `updated_after=YYYY-MM-DDThh:mm:ss.sssZ` (UTC)
- `scheduled_time_from=YYYY-MM-DDThh:mm:ss` (local)
- `scheduled_time_to=YYYY-MM-DDThh:mm:ss` (local)

Pagination:
- `limit` (default 1000, max 2000)
- `offset`

Response:
- `hasNextPage` boolean
- `nextPageUrl` string
- `items` array of reservation objects

### 3.2 Fields we ingest (minimum)
- `id` (reservation_id)
- `rid`
- `confirmation_id`
- `state`
- `scheduled_time` (local)
- `scheduled_time_utc`
- `party_size`
- `created_date` (local)
- `updated_at_utc`
- `seated_time` / `seated_time_utc` (nullable)
- `done_time` / `done_time_utc` (nullable)
- `origin`
- `table_number` (array)

POS linkage:
- `pos_data[].check_id`
- `pos_data[].pos_sub_total`
- `pos_data[].pos_tax`
- `pos_data[].pos_tip`
- `pos_data[].pos_total_spend`
- `currency_code`
- `currency_denominator`

Important note from OpenTable docs:
- `arrived_time` currently not operational (do not rely on it).

---

## 4) Incremental sync algorithm

### 4.1 Cursor storage
Firestore doc:
- `integrations/{org_id}/opentable/{location_id}`:
  - `reservations_cursor_utc` (TIMESTAMP)

We store the maximum `updated_at_utc` we have processed.

### 4.2 Intraday sync (every 15 minutes)
For each location:
1. `cursor_start = reservations_cursor_utc - 30 minutes`
2. `cursor_end = now_utc`
3. Call `/sync/v2/reservations` with:
   - rid
   - updated_after = cursor_start
   - scheduled_time_from = today 00:00 local
   - scheduled_time_to = tomorrow 23:59 local (configurable)
   - limit=2000, offset loop
4. Write RAW and MERGE into canonical `fact_reservation`
5. Update cursor to `max(updated_at_utc)` observed (or cursor_end if none)

### 4.3 Nightly sync (last 7 days)
Same, but scheduled_time range covers last 7 days → today+1, and updated_after covers last 7 days.

---

## 5) Derived metrics rules (used by aggregates)

### 5.1 Booked covers (definition)
For a given business date:
- include party_size where reservation state is NOT in:
  - Cancelled
  - NoShow
- include Confirmed + Seated + Done
- if state changes to Cancelled later, nightly backfill fixes it.

### 5.2 Seated covers
- include party_size where state in:
  - Seated, Done, Paid, etc. (states that mean “arrived and served”)
- Primary rule: if `seated_time` is non-null → treat as seated.

### 5.3 Turn time (service duration)
Compute:
- seated_to_done_minutes = done_time - seated_time (when both exist)
- scheduled_to_done_minutes = done_time - scheduled_time (fallback)

We do not show this metric if <30 samples in the range (prevents noisy dashboards).

### 5.4 Pacing (15-min slots)
We bucket by scheduled_time_local into 15-min slots:
- `slot_start = floor_to_15min(scheduled_time_local)`
Aggregate:
- booked_party_size per slot
- cancelled/no_show per slot (by state)

---

## 6) POS linkage usage (critical feature)
If `pos_data` exists:
- store the `check_id` and spend fields on the reservation record
- this allows:
  - spend per reservation
  - “high value bookings”
  - reservation-to-check reconciliation

If `pos_data` is null:
- do not attempt spend metrics.

---

## 7) Testing strategy

Minimum tests:
- pagination works (limit/offset)
- cursor overlap doesn’t duplicate canonical rows
- currency_denominator conversion:
  - `minor = round(amount / denominator * minor_unit)` OR store as minor based on denominator rules
  - (We recommend storing raw integer + denominator and computing in transforms.)

