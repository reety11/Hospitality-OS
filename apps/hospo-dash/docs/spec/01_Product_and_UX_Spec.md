# 01 — Product and Dashboard UX Spec (Phase 1)

This document defines **exactly what the dashboards show**, why, and how the UI behaves.
It is written for **casual + fine dining** operators (single site → groups).

---

## 1) Product principles (non-negotiable)

### 1.1 Users are time-poor
- Default views must answer: **“What changed, what matters, what should I do?”**
- Every page must load something useful in **< 1 second perceived time** (skeletons + progressive hydration allowed).

### 1.2 Trust beats cleverness
- Every metric must have:
  - A clear definition (“what’s included/excluded”)
  - A clear source (Toast/OpenTable/Xero)
  - A timestamp: “last updated at …”
- Never show a number without context (compare vs last week / vs same day last year if available).

### 1.3 Progressive disclosure
- Default dashboard shows the **fewest** numbers needed for decisions.
- Deeper breakdowns are reachable via **one click** (“View breakdown”, “Show details”).

### 1.4 Performance budget
- The UI can only offer toggles/breakdowns that we can serve from:
  - pre-aggregated tables, or
  - tightly constrained queries (small scans).
- No “free-form” pivoting in phase 1.

---

## 2) Roles and dashboard templates

We ship **role-based templates** (users can switch roles in settings).

### 2.1 Owner / Operator (default)
- Wants: overall performance, anomalies, and whether today is on track.

### 2.2 General Manager (GM)
- Wants: today’s service control (sales, bookings, pacing), team performance.

### 2.3 Ops / Area Manager (multi-site)
- Wants: cross-site comparison, consistency, exceptions.

### 2.4 Finance (optional template in phase 1)
- Wants: AP/AR, cash movement signals, category spend, “are we paying too much”.

**Decision:** Phase 1 ships with Owner + GM templates. Ops/Finance templates can be added using the same pages but different defaults.

---

## 3) Navigation (pages) and what decisions they enable

### 3.1 Overview (default landing)
**Decisions enabled**
- “Are we having a good day?”
- “Where do I need to intervene today?”

**Top row KPI strip (always visible)**
- Net Sales (today, MTD)
- Covers (today)
- Avg Check / Spend per Cover (today)
- Booked Covers remaining today (OpenTable)
- Labour Cost % (yesterday + last 7 days; today if available)
- “Cash / Bank” headline (if Xero bank balance enabled) or “AP due next 7 days” as fallback

**Main modules**
1. **Today on track**
   - Sales so far vs same weekday last 4 weeks (sparkline + %)
   - Covers so far vs booked + walk-in estimate (if available)
2. **Service pressure**
   - Pacing “heat strip”: next 2 hours booked covers vs capacity
   - Alert if >X covers in 15 minutes above target
3. **Exceptions**
   - Refunds/voids unusually high
   - No-show spike today
   - Labour cost yesterday unusually high vs last 4 comparable days

**Default vs secondary**
- Default: the above 3 modules only
- Secondary (click-through): detailed drill downs by location / daypart

### 3.2 Sales
**Decisions enabled**
- “What’s driving sales changes?”
- “What items are winning/losing?”
- “Are comps/discounts hurting margin?”

**Core charts**
1. Sales trend (daily) for selected range
2. Sales by daypart (Lunch/Dinner) — if supported by POS timestamps
3. Channel mix (dine-in / takeout / delivery) — depends on Toast order source

**Top Items card (critical: metric toggle)**
- A single card with a toggle:
  - **Rank by Revenue (£)** vs **Rank by Quantity (#)**
- Why this matters:
  - Quantity highlights operational load (kitchen throughput)
  - Revenue highlights commercial contribution
- Default: Revenue
- Secondary toggle: Quantity

**Breakdown toggle pattern (recommended)**
- For a small set of charts we allow **breakdown toggles** (predefined):
  - “By Menu Category” vs “By Item”
  - “By Server” vs “By Daypart”
- Guardrail: max 2–3 breakdown options per chart.

### 3.3 Reservations & Service
**Decisions enabled**
- “Are we pacing correctly?”
- “Are we overbooking or underbooking?”
- “Are no-shows/cancellations hurting us?”
- “How long are tables taking?”

**Core metrics**
- Booked covers today (total, remaining)
- Seated covers today (to date)
- No-show rate (last 7 / 28 days)
- Cancellation rate and late cancellations
- Average turn time (scheduled→done, seated→done) when available
- Spend per reservation (if `pos_data` provided by OpenTable)

**Pacing metric (explicit definition)**
- We define **Pacing Load** for each future 15-minute slot:
  - `booked_party_size_in_slot / target_capacity_in_slot`
- We define **target capacity** as:
  - restaurant-configured covers-per-15-min (manual in Settings), OR
  - learned median covers-per-15-min for that weekday/time (phase 2)
- UI:
  - heatmap (time slots vs load %)
  - “next 2 hours” summary with red/yellow/green

**Reservation ↔ POS linkage (explicit rule)**
1. Use OpenTable `pos_data.check_id` when available.
2. Else attempt match using:
   - same date
   - same party size
   - check opened within ±45 min of scheduled_time
   - (optional) table number if POS provides
3. If still no match: show reservation-only metrics; do not fabricate spend.

### 3.4 Labour
**Decisions enabled**
- “Are we staffed appropriately?”
- “Did labour run hot yesterday?”
- “Is FOH/BOH balance correct?”

**Core metrics**
- Labour cost (£) and Labour cost % of sales
- Labour hours (total)
- **Sales per Labour Hour (SPLH)** = net_sales / labour_hours
- **Labour cost per cover** = labour_cost / covers
- **Labour hours per cover** = labour_hours / covers
- **Headcount per cover** (if staffing count available; otherwise omit)
- Overtime cost (if Toast provides)

**Notes on feasibility**
- Labour “today” is often unreliable until clock-outs are done.
- Phase 1 default: show **yesterday** and **last 7 days** as primary.
- If intraday clock-ins exist: show “on shift now” as secondary.

### 3.5 Finance (Xero-driven, phase 1 “lite”)
**Decisions enabled**
- “What bills are due soon?”
- “Are we spending more than usual?”
- “Cash risk in next 7–14 days?”

**Core metrics**
- Bills due next 7 / 14 days (sum)
- Overdue bills (sum)
- Sales vs deposits (if bank feed exists)
- Top vendor spend (last 28 days)

**AP / invoicing source**
- Primary: Xero bills/invoices (what’s in the accounting system is “truth” for finance teams).
- Reality: some operators don’t enter bills promptly → dashboards show “data freshness” warning.

**Optional add-on (phase 2): invoice scanning**
- If needed, we can offer invoice capture via Document AI.
- This is a separate product tier (per-page cost passed through + margin).

---

## 4) Global UI controls (standardised)

### 4.1 Global time range selector (always top-right)
Options:
- Today (intraday mode)
- Yesterday
- Last 7 days
- Last 28 days
- MTD
- Custom range (max 365 days for phase 1)

### 4.2 Location selector (multi-site)
- Single-site: hidden
- Multi-site: dropdown (All sites + individual sites)

### 4.3 “Freshness” indicator
Each page shows:
- “Sales last updated: HH:MM”
- “Bookings last updated: HH:MM”
- “Finance last updated: YYYY-MM-DD HH:MM (nightly)”

---

## 5) Visualisation & interaction patterns (no clutter)

### 5.1 The “Switchable chart” pattern (where we will use it)
We include switches only when:
- it answers a common question, and
- it can be served from a pre-aggregated or constrained dataset.

Phase 1 switch candidates (explicit):
1. **Top Items**: Revenue ↔ Quantity
2. **Sales Trend**: Net Sales ↔ Covers ↔ Avg Check
3. **Labour**: Labour % ↔ SPLH ↔ Labour cost/cover
4. **Reservations pacing**: Covers ↔ Tables (if tables supported)

### 5.2 Guardrails for switches
- Maximum 3 modes per chart.
- The switch changes the **metric**, not the whole page.
- Each mode maps to a known backend query (no dynamic SQL from the browser).

### 5.3 Tables (for power users) — but not default
- “Show table” expands beneath chart.
- Table is paginated (server-side), default 25 rows.

---

## 6) Notes on “menu engineering” and “theoretical vs actual”

### 6.1 Menu engineering (phase 1 vs phase 2)
Menu engineering needs item-level **margin**:
- margin requires item recipe cost (or theoretical cost).

**Phase 1**
- We can do “popularity” (quantity) and revenue contribution from Toast.
- We cannot do true engineering quadrants (Star/Plowhorse/Puzzle/Dog) without costs.

**Phase 2**
- When inventory/recipes exist (e.g., MarketMan/others), we add:
  - theoretical COGS per item
  - contribution margin per item
  - quadrant classification

### 6.2 Recipe-level theoretical vs actual (why it’s “later”)
It is “later” for two reasons:
1. **Data dependency**: not all sites have inventory systems; not all have recipe mapping quality.
2. **Complexity**: even when possible, cross-vendor reconciliation (sales item ↔ recipe item ↔ unit conversions) is where systems break.

**Important: if the inventory vendor already computes variance**
Yes — if a system like MarketMan exposes:
- theoretical usage,
- actual usage,
- variance by item/ingredient,
then we should **ingest their computed numbers** in phase 2 and treat them as the first “truth”.
We can still add our own recalculation later, but it is not required for MVP.

