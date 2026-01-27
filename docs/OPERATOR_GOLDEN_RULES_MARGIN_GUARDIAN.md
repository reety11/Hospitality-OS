# OPERATOR_GOLDEN_RULES_MARGIN_GUARDIAN — Margin Guardian v0.1

_Last updated: 2026-01-13_

This document captures operator intent and behavioural rules for Margin Guardian.

**Canonical numeric defaults** live in:
- `docs/schemas/margin_guardian_config.schema.json`
- plus shared: `docs/schemas/tenant_config.schema.json` and `docs/schemas/site_config.schema.json`

If prose and schema disagree, **the schema wins**.

---

## 1) What Margin Guardian is (and is not)

### Is
- A margin exception detector and resolver: **find → explain → propose actions → follow up**.
- A translator of inventory-system variance into **ranked likely causes**, evidence, and tasks.
- A way to keep supplier cost reality accurate using **invoice-derived** prices.

### Is not
- A replacement for the inventory/procurement system.
- A tool that auto-changes prices/recipes/orders.
- A “blame engine”. It must never accuse theft or negligence.

---

## 2) The two margin numbers (required behaviour)

Margin Guardian shows **two views** whenever possible:

1) **Inventory-reported variance/margin**
   - Source: inventory tool (MarketMan) variance reports.
   - This is the “ground truth headline” because it reflects the client’s configured exclusions (family meals, comps, transfers, etc.) as managed in the inventory tool.

2) **Invoice-adjusted variance/margin (coverage-aware)**
   - Same usage/variance quantities as inventory view, but re-costed using invoice-derived unit costs where items can be mapped.
   - This view must always display a **coverage %** and be labelled as partial when mapping coverage is low.

**Rule:** Never present invoice-adjusted as “the truth” if coverage is partial. It is a diagnostic overlay, not a replacement.

---

## 3) Mapping workflow rules (automation-first)

Humans will not maintain full mapping manually.

### Required behaviour
- Auto-map high-confidence matches.
- Only request human confirmation for **low-confidence, high-impact** items.
- Enforce a strict per-cycle cap (default 10–20) on confirmation requests.
- Prefer matching invoice lines to purchase order lines (invoice ↔ PO ↔ inventory item) when possible.

### Operator experience goal
A GM/Head Chef should spend **<10 minutes per week** confirming mappings.

---

## 4) Variance investigations (how to think about causes)

High-probability root causes include:
- Stock count errors (fat fingers, unit mismatches)
- Incorrect/missing recipes or portions drifting
- Supplier price creep not reflected in cost lists
- Waste/spoilage (if logged)
- Transfers/credits mismatches (if logged)

### Confidence rules
- High-confidence findings can generate proposed tasks automatically.
- Low-confidence findings must ask a “confirm” question and propose a light check, not a heavy workflow.

---

## 5) Notification rules (reduce fatigue)

Margin is important but rarely urgent during service.

Default behaviour:
- Weekly pack is **P2**.
- Material items may be **P1**, but are queued until after service by default.
- P0 is rare for margin and should only be used for immediate supply/price shocks that affect near-term service decisions.

(See `docs/notifications_policy.md` and site config overrides.)

---

## 6) Language and tone (non-negotiable)

- Use “unexplained variance” not “theft”.
- Use “possible cause” + confidence label.
- Provide a concrete next step: recount, confirm mapping, verify recipe yield, check invoice/PO price, etc.
- Always attach evidence links (dashboard + relevant invoice/variance references).

---

## 7) What counts as “good enough” setup for value

Margin Guardian should produce value even when setup is imperfect, but it must be honest about coverage:
- Recipe coverage % for top-selling items
- Mapping coverage % for invoice-adjusted view
- Data availability flags (waste logs, transfers)

**Rule:** If coverage is low, the agent should create tasks to improve coverage, but keep the weekly pack useful by focusing on what it can explain confidently.

---
## Addendum (2026-01-13) — Operator calibration defaults (adaptive thresholds + low-sales menu review)

### A) Alerting thresholds should be site-adaptive (no default absolute £)
Per decision **D-038**, Margin Guardian avoids fixed absolute £ thresholds by default because “big” varies by site.
Default behaviour:
- If the site has enough history: thresholds adapt using historical baselines (P1≈p95, P2≈p90).
- If the site is new (“cold start”): thresholds use pp + % of sales.

These knobs are configurable in:
- `agents.margin_guardian.notifications` (see `docs/schemas/margin_guardian_config.schema.v0.2.json`)

### B) Menu engineering must surface low-sales candidates
Per decision **D-039**, items with low unit sales over the primary window (default 28 days) are candidates for review.
Rules:
- Items below classification sample size are still shown as low-sales candidates when they are low volume AND low total contribution (percentile-based).
- High-ticket items (e.g., wines) are handled with guardrails (higher avg price → lower units threshold; also contribution-aware).

These knobs are configurable in:
- `agents.margin_guardian.menu_engineering.low_sales_review` (see schema v0.2)
