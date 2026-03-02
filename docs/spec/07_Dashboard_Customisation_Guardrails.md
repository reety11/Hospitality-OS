# 07 — Dashboard Customisation (Guardrails and Safer Alternatives)

You asked about user-customisable dashboards (choose metrics, chart types, layout).

This is feasible only if we **constrain it heavily**. Full free-form customisation is a common way analytics products become slow, fragile, and impossible to support.

---

## 1) Honest assessment: full custom dashboards are a bad MVP idea

### Why it goes wrong
- Users create slow queries without knowing (or caring).
- Support becomes impossible (“my dashboard is broken” → endless permutations).
- Every new metric requires backward-compatibility with old saved dashboards.
- You end up building a BI tool instead of a restaurant product.

**Decision:** Phase 1 does **not** allow arbitrary custom chart building.

---

## 2) What we WILL do (safe customisation)

### 2.1 Saved “Views” (recommended)
Users can save:
- date range defaults
- location defaults
- metric toggle defaults (e.g., Top Items = quantity)

This delivers 80% of the value without performance risk.

### 2.2 Rearrange cards within a fixed set
Allow users to:
- hide/show cards from a curated catalog
- reorder cards
- choose between 2–3 variants of some cards (the safe toggle modes)

We do NOT allow:
- arbitrary SQL
- arbitrary group-bys
- arbitrary joins

---

## 3) Guardrails (implementation rules)

### 3.1 Card catalog
We maintain a hardcoded catalog:
- card_id
- title
- description
- allowed_params (enum)
- endpoint to call
- required integrations (Toast/OpenTable/Xero)

Example:
- card_id: `top_items`
- allowed_params:
  - rank: [revenue, quantity]
  - range: [today, last7, last28, mtd]

### 3.2 Validation happens server-side
When a user saves a layout:
- API validates:
  - card_ids exist
  - params are allowed enums
  - user has access to location(s)

Invalid layouts are rejected.

### 3.3 Performance budget per card
Each card endpoint must have:
- max rows returned
- guaranteed partition filters
- query cost limit (bytes scanned) — enforced by design, not hope

---

## 4) Storage model for layouts (explicit)

Store in Firestore:

Collection: `dashboard_layouts`
Document id: `{org_id}:{user_id}:{dashboard_key}`

Fields:
- org_id
- user_id
- dashboard_key (overview|sales|reservations|labour|finance)
- layout_version INT
- cards: ARRAY of
  - card_id STRING
  - position INT
  - params MAP (string→string)
- updated_at TIMESTAMP

---

## 5) If we ever want “full customisation” later

Only do it if:
- we have a large team to support it
- customers demand it explicitly
- we can sandbox query generation safely

Safer approach:
- expose a “report builder” limited to:
  - a single fact table at a time
  - a controlled set of dimensions
  - strict row limits
  - pre-aggregated sources only

But again: this is not phase 1.

