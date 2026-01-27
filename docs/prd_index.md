# PRD Index

This file lists the expected PRDs (one per agent). Create them under `prds/`.

## Agents
- `service_sentinel` → `prds/prd_service_sentinel.json`
- `reservations_yro` → `prds/prd_reservations_yro.json`
- `margin_guardian` → `prds/prd_margin_guardian.json`
- `prep_planner_ppp` → `prds/prd_prep_planner_ppp.json`
- `basket_builder` → `prds/prd_basket_builder.json`
- `labour_optimizer` → `prds/prd_labour_optimizer.json`
- `virtual_controller` → `prds/prd_virtual_controller.json`
- `overhead_sentinel` → `prds/prd_overhead_sentinel.json`
- `demand_driver` → `prds/prd_demand_driver.json`
- `facilities_optimizer` → `prds/prd_facilities_optimizer.json`
- `compliance_guardian` → `prds/prd_compliance_guardian.json`
- `executive_advisor` → `prds/prd_executive_advisor.json`

## Shared platform PRDs (optional)
- `prds/prd_platform_shared.json` (connectors, canonical model, notification service, dashboard shell)
---

## Note (2026-01-12) — Versioned PRDs
PRDs may be versioned to avoid overwrite (e.g., `prds/prd_virtual_controller_v0.1.json`).  
`prds/prd_virtual_controller.json` may be used as a lightweight pointer to the latest version.

---

## Addendum (2026-01-12) — Build Plans and Ralph PRDs are required

Per decision **D-030**, every agent should have:
- PRD Spec: `prds/prd_<agent_id>_vX.Y.json` (+ optional pointer `prds/prd_<agent_id>.json`)
- Build Plan: `build_plans/build_plan_<agent_id>_vX.Y.json`
- Ralph PRD: `ralph/prd_<agent_id>_vX.Y.json`

`PRDs/` is legacy and should not receive new work.

---

## Additions (2026-01-16) — Action Hub

- `action_hub` → `prds/prd_action_hub.json`
---

## Additions (2026-01-26) — Onboarding + Cadence Engine

- `onboarding` → `prds/prd_onboarding.json`
- `cadence_engine` → `prds/prd_cadence_engine.json`

---

## Additions (2026-01-26) — Organisational Memory

- `org_memory` → `prds/prd_org_memory.json`

---

## Additions (2026-01-27) — v0.1 scope clarification

- `service_sentinel` appears in historical planning docs but **has no PRD in this pack**.
  - **v0.1 build scope:** exclude `service_sentinel` unless/until a PRD is created and added to `prds/`.
- WhatsApp references in older docs are superseded by Telegram-first decisions for v0.1 pilots (D-050).
