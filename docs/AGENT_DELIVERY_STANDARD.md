# AGENT_DELIVERY_STANDARD — PRD vs Build Plan vs Ralph (Canonical)
_Last updated: 2026-01-12_

This document defines the **standard deliverables** for building any Hospo‑OS agent.

It exists to reduce build drift when using **Codex with Ralph loops** and to make each agent build reproducible in a fresh chat.

---

## 1) Canonical artifacts (required for every agent)

For every agent `<agent_id>`, produce **three** build artifacts:

1) **PRD Spec (Implementation Contract)**
   - **Path:** `prds/prd_<agent_id>_vX.Y.json`
   - **Purpose:** the **authoritative implementation contract** (scope, triggers, data contracts, state/memory, alerting, RBAC, tests, cost controls).
   - **Audience:** coding LLM + reviewers.

2) **Build Plan (Executable Story Map)**
   - **Path:** `build_plans/build_plan_<agent_id>_vX.Y.json`
   - **Purpose:** the **incremental story breakdown** used by Ralph loops (small, testable, orderable build steps).
   - **Audience:** coding LLM running loops.

3) **Ralph PRD (Ralph-loops input)**
   - **Path (recommended):** `ralph/prd_<agent_id>_vX.Y.json`
     - (Legacy VC format also exists as `ralph/prd.json`; new agents should use the versioned naming above.)
   - **Purpose:** a Ralph-compatible wrapper around the Build Plan stories.
   - **Audience:** Ralph loop runner.

### Pointer file (recommended)
- **Path:** `prds/prd_<agent_id>.json`
- **Purpose:** lightweight pointer to the latest versioned PRD Spec.
- **Allowed overwrite:** this pointer **may be updated** when a new version becomes latest.

---

## 2) Versioning rules (update-never-overwrite)

- **Versioned files are immutable:** never edit historical files like `prd_<agent>_v0.1.json`. Create `v0.2`, `v0.3`, etc.
- **Pointer files can change:** `prds/prd_<agent>.json` may be updated to point to the newest version.
- **Legacy directories remain for history only:**
  - `PRDs/` is considered **legacy** and should not receive new work.

---

## 3) “Golden rules” are configuration (canonical schemas)

Operator defaults and thresholds must be **machine-readable configuration**, not only prose.

### Canonical source of truth for defaults
- **Tenant-level defaults:** `docs/schemas/tenant_config.schema.json`
- **Site-level defaults:** `docs/schemas/site_config.schema.json`

**Important:** Markdown docs like `docs/OPERATOR_GOLDEN_RULES.md` are helpful context, but numeric defaults in prose can drift.
Implementation MUST rely on config schemas for defaults and onboarding fields.

### How to extend config for a new agent
When an agent introduces new thresholds, policies, or tuning parameters:
- Add them as **new fields** to the relevant config schema (tenant or site), or
- If a new schema is cleaner, create:
  - `docs/schemas/<agent_id>_config.schema.json`
  - and reference it from the agent PRD Spec.

(Decision log should record the default values + rationale.)

---

## 4) Agent-specific golden scenarios and golden rules

The existing `docs/GOLDEN_SCENARIOS.md` and `docs/OPERATOR_GOLDEN_RULES.md` were originally written for the **Virtual Controller** and may not apply to other agents.

For each new agent, create agent-specific versions:
- `docs/GOLDEN_SCENARIOS_<AGENT_ID>.md`
- `docs/OPERATOR_GOLDEN_RULES_<AGENT_ID>.md`

These documents should:
- describe end-to-end fixture tests required before “client-ready”
- explain operator intent and workflow reality
- but keep **configurable numeric defaults** in the config schemas

---

## 5) Canonical source hierarchy (to avoid drift)

When artifacts conflict, treat the following as highest → lowest authority:

1) `docs/decisions_log.md` (and `.yaml`) — accepted decisions win
2) `docs/system_contracts.md` and schema files under `docs/schemas/`
3) `prds/prd_<agent>_vX.Y.json` — implementation contract for that agent
4) `build_plans/build_plan_<agent>_vX.Y.json` — story map derived from PRD
5) `ralph/prd_<agent>_vX.Y.json` — Ralph wrapper derived from Build Plan
6) Prose-only notes (anything not referenced above)

---
## Addendum (2026-01-13) — Unified tenant/site config for all agents (Option A)

Per decisions **D-037**, **D-038**, and **D-039**, configuration is now standardised for all agents:

### Canonical config schemas (new builds)
- **Tenant config (core):** `docs/schemas/tenant_config.schema.v0.2.json`
- **Site config (core):** `docs/schemas/site_config.schema.v0.2.json`

Agent-specific configuration lives under:
- `agents.<agent_id>` within the tenant/site config objects.

### Agent config schemas referenced by v0.2 core schemas
- `docs/schemas/virtual_controller_config.schema.v0.2.json`
- `docs/schemas/margin_guardian_config.schema.v0.2.json`
- `docs/schemas/margin_guardian_site_overrides.schema.v0.2.json`

### Legacy note
The original Virtual Controller schemas remain in place for history/backward compatibility:
- `docs/schemas/tenant_config.schema.json`
- `docs/schemas/site_config.schema.json`

New agents must **not** add bespoke standalone config files unless explicitly required; extend the v0.2 core schemas instead.


---

## Addendum (2026-01-13) — Core config schema versions and “latest” pointers

Core tenant/site configuration schemas have evolved beyond the initial v0.2 release.

### Current recommended core schemas (use these for new agent builds)
- Tenant config core: `docs/schemas/tenant_config.schema.v0.3.json`
- Site config core: `docs/schemas/site_config.schema.v0.3.json`

### Convenience pointers (safe to reference in PRDs/build plans)
To reduce drift when the core schemas version, the following pointer schemas may be referenced:
- `docs/schemas/tenant_config.schema.latest.json` → latest tenant core schema
- `docs/schemas/site_config.schema.latest.json` → latest site core schema
- `docs/schemas/margin_guardian_config.schema.latest.json` → latest MG tenant block schema
- `docs/schemas/margin_guardian_site_overrides.schema.latest.json` → latest MG site override schema
- `docs/schemas/virtual_controller_config.schema.latest.json` → latest VC tenant block schema

**Rule:** versioned schema files are immutable; pointer schema files may be updated when new versions become “latest”.
