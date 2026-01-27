# PRD Authoring Rules (for new agent builds)

When writing a PRD for an agent, treat this as mandatory.

## Required inputs (must read)

- docs/decisions_log.md
- docs/agent_registry.yaml
- docs/system_contracts.md
- docs/event_taxonomy.md
- docs/rbac_matrix.md
- docs/notifications_policy.md
- docs/security_privacy.md
- docs/OPERATOR_GOLDEN_RULES.md
- docs/GOLDEN_SCENARIOS.md
- docs/master_feature_ledger.md
- docs/requirements_traceability.md

## PRD must include

1. **Trigger Matrix**
   - Event triggers (from event_taxonomy)
   - Scheduled runs (cron, timezone)
   - Idempotency keys

2. **Alert Policy**
   - Severity mapping P0/P1/P2
   - Quiet hours and during-service policy
   - Recipient routing by role + site

3. **Data model**
   - BigQuery schema changes (tables, partitions, retention)
   - GCS object layout for raw docs

4. **Deterministic vs LLM boundary**
   - Deterministic computations in BQ/code
   - LLM usage gated by thresholds and structured outputs

5. **Approvals & guardrails**
   - Which actions require approval
   - Who can approve
   - Max allowed change (e.g., +/- covers, +/- price, etc.)

6. **Testing**
   - Golden scenario fixtures
   - Unit tests for core logic
   - Integration tests with mocked connectors
   - Cleanroom gate

7. **Operational controls**
   - Cost metering
   - Logging + tracing
   - Rate limiting and retries
   - Failure modes and fallbacks

## Terraform / tooling rule (avoid getting stuck)

- Validation scripts MUST NOT require system tools that may be missing (e.g., terraform).
- Either:
  - include a preflight step that checks for the tool and fails fast with instructions, or
  - make infra checks optional/skippable in CI for local loops (preferred for agentic coding loops).

## Traceability update

When PRD is final, update docs/requirements_traceability.md for requirements covered by the agent:
- populate story IDs
- add test references

---

## Addendum (2026-01-12) — Standard artifacts and config canonicality

These rules apply to **every agent** going forward (see decisions **D-030** and **D-031** and `docs/AGENT_DELIVERY_STANDARD.md`).

### A) PRD Spec vs Build Plan (both required)

For each agent `<agent_id>` you must produce:

- **PRD Spec (implementation contract):** `prds/prd_<agent_id>_vX.Y.json`
- **Build Plan (executable story map):** `build_plans/build_plan_<agent_id>_vX.Y.json`
- **Ralph PRD (Ralph loops input):** `ralph/prd_<agent_id>_vX.Y.json`
- **Pointer file (recommended):** `prds/prd_<agent_id>.json` → points to latest versioned PRD spec

Notes:
- Versioned files are immutable. Create a new version rather than editing prior versions.
- Pointer files may be updated.
- The legacy directory `PRDs/` is for history only (do not add new work there).

### B) Golden rules must be schemas (not just prose)

If your PRD relies on thresholds/policies (materiality, confidence cutoffs, quiet hours, etc.):
- Put the actual defaults in config schemas:
  - `docs/schemas/tenant_config.schema.json`
  - `docs/schemas/site_config.schema.json`
  - or a new `docs/schemas/<agent_id>_config.schema.json` if cleaner

Markdown “golden rules” docs are explanatory and may drift; do not implement numeric defaults from prose unless it matches schema defaults.

### C) Golden scenarios are agent-specific

The files `docs/GOLDEN_SCENARIOS.md` and `docs/OPERATOR_GOLDEN_RULES.md` were originally written for Virtual Controller.
For new agents, create:
- `docs/GOLDEN_SCENARIOS_<AGENT_ID>.md`
- `docs/OPERATOR_GOLDEN_RULES_<AGENT_ID>.md`
## Addendum (2026-01-13) — Config schemas for new agents

Per decision **D-037**, new agents MUST use:
- `docs/schemas/tenant_config.schema.v0.2.json`
- `docs/schemas/site_config.schema.v0.2.json`

Agent-specific configuration MUST be namespaced under `agents.<agent_id>` and referenced from these schemas.

Note: legacy VC-only schemas remain for history/backward compatibility and should not be extended for new agents.


---

## Addendum (2026-01-13) — Core config schemas now v0.3

Where PRDs refer to core tenant/site configuration schemas, use the latest versions:

- `docs/schemas/tenant_config.schema.v0.3.json` (or pointer `docs/schemas/tenant_config.schema.latest.json`)
- `docs/schemas/site_config.schema.v0.3.json` (or pointer `docs/schemas/site_config.schema.latest.json`)

This version bump supports improved Margin Guardian menu calibration (D-040). v0.2 remains supported for existing tenants.
