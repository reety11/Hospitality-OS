# GOLDEN_SCENARIOS_MARGIN_GUARDIAN — Margin Guardian v0.1

_Last updated: 2026-01-13_

These golden scenarios define the **minimum fixture-driven test set** required before declaring Margin Guardian v0.1 production-candidate.

Conventions:
- Scenario IDs: `GS-MG-##`
- Stories referenced: `MG-###` (from `build_plans/build_plan_margin_guardian_v0.1.json`)
- All tests must run with **fixtures only** (no live credentials).

---

## GS-MG-01 — Standard post-stocktake weekly pack (high coverage)

**Goal:** Produce a weekly pack with ranked drivers, two margin views, and actionable tasks.

**Fixtures**
- MarketMan export: stocktake header + stocktake lines
- MarketMan export: variance lines (ingredient/SKU-level)
- Inventory item master + recipes present for top selling items
- Invoice lines (VC tables) include quantities/uom for main suppliers and can be mapped with high confidence

**Trigger**
- Pub/Sub event: `stocktake.completed` (site_id set)

**Expected**
- One P2 `weekly_margin_pack` alert created (dashboard + WhatsApp summary)
- Pack includes:
  - Top 5 variance drivers by £
  - Inventory-reported variance view
  - Invoice-adjusted variance view (coverage ≥ 80% for top 5)
  - Ranked likely causes with evidence bundle links
- Proposed tasks created (approval-gated), e.g.:
  - “Confirm stocktake count for X” (if confidence indicates)
  - “Review recipe mapping for Y” (if missing)
  - “Negotiate price for Z” (if price creep material)
- Audit log contains run record + outputs

**Stories**
- MG-006, MG-006B, MG-006C, MG-017, MG-018, MG-024, MG-025, MG-028

---

## GS-MG-02 — Low mapping coverage and confirm-queue cap enforcement

**Goal:** System must not overwhelm staff with mapping tasks and must show coverage clearly.

**Fixtures**
- Invoice lines contain messy descriptions and lack PO references for many lines
- Only ~30% of invoice items match with high confidence
- Total potential mapping candidates > 100

**Trigger**
- `stocktake.completed`

**Expected**
- Weekly pack created with explicit mapping coverage:
  - Coverage metrics shown for top variance drivers
  - Clear language: “Invoice-adjusted view is partial; coverage 30%”
- Mapping confirm queue created with **≤ configured cap** (default 20), prioritised by estimated £ impact
- Remaining items are not requested for confirmation; they are deferred with “backlog” counters
- No WhatsApp spam: mapping backlog is P2 by default

**Stories**
- MG-003, MG-006C, MG-024, MG-026

---

## GS-MG-03 — Fat-finger stock count creates false variance; anomaly detection catches it

**Goal:** Detect obvious count entry errors and propose recount task.

**Fixtures**
- Prior stocktake count for item A: 10 (units)
- Current stocktake count for item A: 1000 (units) with no plausible purchase spike
- Variance line indicates item A as top negative variance

**Trigger**
- `stocktake.completed`

**Expected**
- Finding: `stock_count.fat_finger_suspected` with evidence (historical baseline + step change)
- Proposed task: “Recount item A” assigned to Head Chef/BOH
- Attribution ranks “stock count anomaly” as top likely cause for item A variance
- Language remains non-accusatory

**Stories**
- MG-013, MG-017, MG-018, MG-025

---

## GS-MG-04 — Unit mismatch (case vs each) detected

**Goal:** Prevent incorrect units from contaminating variance analysis.

**Fixtures**
- Inventory item base_uom = `each`
- Stocktake line entered in `case` without pack metadata or conversion
- Variance line shows large discrepancy

**Trigger**
- `stocktake.completed`

**Expected**
- Finding: `stock_count.unit_mismatch` with explicit conversion failure and required metadata fields
- Proposed task: “Fix unit/pack metadata for item X” or “Recount using correct unit”
- Weekly pack includes this as a high-confidence driver if impact material

**Stories**
- MG-005, MG-013, MG-017

---

## GS-MG-05 — Missing recipe mapping for a top-selling menu item

**Goal:** Catch and resolve recipe coverage gaps quickly.

**Fixtures**
- Sales (from POS or inventory integrated sales) show menu item M in top 10 by revenue
- Recipe catalog missing mapping for M
- Variance drivers include ingredients used by M

**Trigger**
- Daily watchlist (scheduled) OR weekly pack after stocktake

**Expected**
- P2 watchlist item: “Missing recipe mapping for M (top seller)”
- Proposed task: “Map recipe for M” assigned to Head Chef, with link to where to fix it (inventory tool)
- Confidence is moderate and labeled as “coverage gap” not “variance root cause” unless supported

**Stories**
- MG-014, MG-024, MG-025

---

## GS-MG-06 — Recipe unrealistic portion / yield issue flagged

**Goal:** Identify high-likelihood portion/yield problems without guessing.

**Fixtures**
- Recipe component quantity for ingredient I is 2–3× higher than historical implied usage
- Or recipe uses units inconsistent with typical yields
- Variance drivers include ingredient I

**Trigger**
- `stocktake.completed`

**Expected**
- Finding: `recipe.portion_outlier` (low/medium confidence if data limited)
- Proposed task: “Confirm portion/yield for recipe R” with recommended measurement steps
- System does not auto-edit recipe; it proposes checks

**Stories**
- MG-014, MG-017, MG-018

---

## GS-MG-07 — Invoice price creep creates P1 alert (material)

**Goal:** Detect supplier price rises early and quantify impact.

**Fixtures**
- Invoice-derived unit cost for ingredient X increases by ≥ configured threshold (e.g., +10%)
- Recent purchase volumes imply ≥ configured £ impact

**Trigger**
- Daily watchlist (scheduled) OR invoice.processed events (bundled)

**Expected**
- P1 alert: “Price increase detected for X (+12%); est impact £___/week”
- Evidence includes invoice references and time series
- If inventory system cost is stale, include “MarketMan cost list not updated” note
- Task: “Review supplier price / negotiate / consider menu price review” (approval-gated)

**Stories**
- MG-006B, MG-015, MG-024, MG-026

---

## GS-MG-08 — LLM summary is schema-valid and does not invent numbers

**Goal:** Ensure LLM adds narrative value without hallucination.

**Fixtures**
- A weekly pack with at least 3 deterministic findings and proposed tasks
- Config: llm_summary.enabled = true
- Materiality threshold met

**Trigger**
- `stocktake.completed` (weekly pack)

**Expected**
- LLM output validates against `docs/schemas/margin_guardian_llm_summary.schema.json`
- Summary references only numbers present in deterministic context
- If validation fails, system falls back to deterministic templated summary and logs the failure

**Stories**
- MG-029, MG-028

---

## GS-MG-09 — Waste logs missing: safe fallback language

**Goal:** Avoid blame when data is absent.

**Fixtures**
- Variance is material but no waste logs exist in exports

**Trigger**
- `stocktake.completed`

**Expected**
- Pack labels “Waste data: unavailable” and uses “unexplained variance” framing
- Proposed task is optional and framed as process improvement (e.g., “Enable waste logging for top 5 waste-prone items”), not accusatory

**Stories**
- MG-016, MG-017, MG-024
---
## Addendum (2026-01-13) — New golden scenarios for operator calibration (v0.2)

### GS-MG-08: Baseline-adaptive thresholds vs cold-start fallback
**Given**
- Site A has >= 8 historical stocktake periods with variance metrics.
- Site B has only 1 historical period.
**When**
- A new stocktake variance pack is generated for both sites.
**Then**
- Site A uses baseline percentiles for P1/P2 thresholds (as configured).
- Site B uses cold-start thresholds (pp + % of sales) and clearly labels that baselines are not established.

### GS-MG-09: Menu low-sales candidates surfaced below sample size
**Given**
- A menu item sells 12 units in 28 days and has low total contribution (bottom quartile within category).
- Another menu item sells 12 units in 28 days but has high total contribution (top quartile).
**When**
- Weekly menu pack is generated.
**Then**
- The low-contribution item appears in “low-sales candidates”.
- The high-contribution item does not appear as a low-sales concern (it may still appear in general reporting).

### GS-MG-10: Unified config merge (tenant defaults + site overrides)
**Given**
- Tenant config sets Margin Guardian default scope to food_only and during_service_default=queue_all.
- Site override sets scope to food_and_beverage and during_service_override=allow_selected_p1.
**When**
- A pack is generated during service.
**Then**
- The site runs with effective scope food_and_beverage and the site override for during-service behaviour.
- The pack clearly shows effective configuration in evidence/context (for auditability).
