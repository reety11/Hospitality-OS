# Hospo-OS Core Pack v2

This folder is the **canonical context pack** to start a new chat per agent without losing system-wide coherence.

## What this pack is for

- You can start a new ChatGPT chat per agent (Margin Guardian, Virtual Controller, YRO, etc.).
- In every chat, **upload this pack** and treat `docs/` as the source of truth.
- The assistant should create/modify PRDs and code that conform to these docs.

## Document precedence (resolve conflicts)

1. `docs/decisions_log.md` (most authoritative — append-only)
2. `docs/system_contracts.md` (schemas for Insight/Task/Evidence/Alert, orchestration envelopes)
3. `docs/agent_registry.yaml` (what agents exist and what they do)
4. `docs/security_privacy.md` (GDPR boundaries, PII rules)
5. `docs/notifications_policy.md` (how/when to alert)
6. `docs/rbac_matrix.md` (who can see/approve what)
7. `docs/system_plan.md` and `docs/tech_stack.md` (narrative + platform blueprint)
8. `docs/OPERATOR_GOLDEN_RULES.md` and `docs/GOLDEN_SCENARIOS.md` (operator heuristics + acceptance scenarios)
9. `docs/onboarding_checklist.md` (what to collect per client)

If two documents disagree, follow the higher-precedence document and create a new decision entry if needed.

## Where PRDs should live

- `/prds/prd_<agent>.json` per agent
- One shared platform PRD if needed (connectors, canonical model, shared services)

Each agent PRD MUST:
- reference these docs explicitly in its "Context files to read"
- include a **Trigger Matrix** (events + schedules)
- include an **Alert Policy** aligned with `notifications_policy.md`
- include RBAC + approval steps aligned with `rbac_matrix.md` and `system_contracts.md`
- include tests/fixtures for golden scenarios

## Starting a new chat

Use `docs/new_chat_starter.md` and paste it into a new ChatGPT chat along with this zip.

---

## Addendum (2026-01-12) — Standard deliverables for every agent (way forward)

Per decisions **D-030** and **D-031**, going forward every agent build should produce:

- **PRD Spec (implementation contract):** `prds/prd_<agent_id>_vX.Y.json` (+ optional pointer `prds/prd_<agent_id>.json`)
- **Build Plan (executable story map):** `build_plans/build_plan_<agent_id>_vX.Y.json`
- **Ralph PRD (Ralph loops input):** `ralph/prd_<agent_id>_vX.Y.json`

Also:
- Treat numeric “golden rule” defaults as **configuration schemas**:
  - `docs/schemas/tenant_config.schema.json`
  - `docs/schemas/site_config.schema.json`
- `PRDs/` is legacy and should not receive new work.
- See `docs/AGENT_DELIVERY_STANDARD.md` for the full standard.


## Latest Codex runbook
- `docs/CODEX_EXECUTION_RUNBOOK_v0_1_4_TELEGRAM_FIRST.md`

## Combined product contract docs
- Hospo-OS Operational API (Action Hub + Shift Reports): `docs/contracts/hospo_os_operational_api.latest.md`
