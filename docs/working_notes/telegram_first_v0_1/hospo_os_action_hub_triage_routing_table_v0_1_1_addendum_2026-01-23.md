# Action Hub — Triage Routing Table (v0.1) — v0.1.1 Addendum (2026‑01‑23)

This is an **append-only refinement** to the previously shared triage routing table.

Reason for change:
- Category-only routing is not enough for hospitality reality.
- Example: **Beverage supplier issues are typically GM-led**, while food supplier issues are often Head Chef-led.

This addendum introduces a lightweight **Workstream/Area dimension** and refines Supplier/Stock routing accordingly.

---

## 0) What changed (summary)

### Added concepts
- **Workstream/Area** tag on candidates/tasks:
  - `FOH`, `BOH`, `BAR`, `FINANCE`, `FACILITIES`, `MARKETING`, `ADMIN`, `UNKNOWN`
- Optional role:
  - **Bar Manager / Beverage Lead** (site-scoped; fallback to GM)

### Refined routing
- **Supplier/Delivery** triage now depends on `workstream` and whether a **credit/claim** is implied.
- **Procurement/Stock** triage now depends on whether it’s **food vs beverage vs non-food**.

---

## 1) Workstream/Area (new routing dimension)

### 1.1 What it is
A single tag that tells us “which part of the operation this work belongs to”.

Allowed values (v0.1):
- `FOH` (front of house)
- `BOH` (kitchen/back of house)
- `BAR` (beverage/bar/wine)
- `FINANCE` (invoice/coding/credit notes)
- `FACILITIES` (maintenance/facilities)
- `MARKETING`
- `ADMIN`
- `UNKNOWN`

### 1.2 How we set it (deterministic-first)
Order of precedence:
1) If user explicitly selects an area (e.g., during task confirmation/triage): **use that**
2) If source is a split shift report section:
   - FOH section → `FOH`
   - BOH section → `BOH`
3) If category implies an area (e.g., Finance/Clarification): infer deterministically
4) If none apply, LLM may suggest `workstream` with confidence, but triager can correct

---

## 2) Optional role: Bar Manager / Beverage Lead

### 2.1 Why
Many sites route beverage supplier issues (wine/beer/spirits) through GM/bar lead, not Head Chef.

### 2.2 Configuration
Per site (optional):
- `bar_manager_user_id` (or beverage lead)

Fallback:
- If not configured → GM/AGM

---

## 3) Supplier/Delivery routing (refined)

Supplier/Delivery candidates/tasks should carry two additional hints where possible:
- `workstream` (FOH/BOH/BAR/FINANCE/UNKNOWN)
- `finance_flag` (boolean) — true when credit note, refund, invoice dispute, claim is implied

### 3.1 Deterministic routing rules (Supplier/Delivery)
1) If `finance_flag = true` → triage to **GM/AGM** (or **Finance Contact** if configured and preferred)
2) Else if `workstream = BAR` → triage to **Bar Manager/Beverage Lead**, fallback **GM/AGM**
3) Else if `workstream = BOH` → triage to **Head Chef/BOH Lead**, fallback **GM/AGM**
4) Else if `workstream = FOH` → triage to **GM/AGM**
5) Else (`UNKNOWN`) → triage to **GM/AGM** (safer default)

### 3.2 How to set finance_flag (deterministic)
Set `finance_flag = true` if instruction text / evidence includes keywords like:
- “credit”, “credit note”, “refund”, “invoice”, “billing”, “charged”, “overcharged”, “claim”, “dispute”

(LLM may also suggest it, but keyword detection is sufficient v0.1.)

---

## 4) Procurement/Stock routing (refined)

Procurement/Stock candidates/tasks should carry:
- `stock_type`: `FOOD`, `BEVERAGE`, `NON_FOOD`, `UNKNOWN` (best-effort)

### 4.1 Deterministic routing rules (Procurement/Stock)
1) If `stock_type = BEVERAGE` or `workstream = BAR` → triage to **Bar Manager/Beverage Lead**, fallback **GM/AGM**
2) Else if `stock_type = FOOD` or `workstream = BOH` → triage to **Head Chef/BOH Lead**, fallback **GM/AGM**
3) Else if `stock_type = NON_FOOD` → triage to **GM/AGM** (often ops/disposables/cleaning)
4) Else (`UNKNOWN`) → triage to **GM/AGM**

### 4.2 How to set stock_type (v0.1 best-effort)
- From supplier mapping in onboarding (preferred)
- From simple keyword heuristics (wine/beer/spirits/keg → beverage; veg/meat/fish → food; cleaning/chemicals/packaging → non-food)
- Or LLM suggestion with confidence

---

## 5) Updated table snippets (only rows affected)

| Category | Primary triager (v0.1.1) | Secondary | Notes |
|---|---|---|---|
| Supplier / Delivery | **Depends on workstream + finance_flag** | GM/AGM fallback | BAR → GM/Bar lead; BOH → Head Chef; finance_flag → GM/Finance |
| Procurement / Stock | **Depends on stock_type/workstream** | GM/AGM fallback | Beverage ordering sits with GM/Bar lead; food sits with Head Chef |

All other category rows remain as previously specified.

---

## 6) Implications for Telegram flows (small but important)

### 6.1 Confirmation cards should optionally ask “Area”
For high-intent intake (tagged bot / email-to-task), the confirmation DM can include a low-friction button:
- “Area: FOH / BOH / BAR / Finance / Facilities”
Default selection comes from LLM; user can override in 1 tap.

This makes routing far more reliable without adding much friction.

---

## 7) Open questions (only if you want to refine further)
1) Do we want `BAR` to be its own workstream everywhere, or treat it as FOH in the smallest sites?
2) For Supplier/Delivery disputes that require credit notes: should those route to **GM** or **Finance Contact** by default?

---

*End of addendum.*
