# CODEX_RALPH_BUILD_RUNBOOK (Hospo‑OS)

_Last updated: 2026-01-14_

This is a plain‑English runbook for building Hospo‑OS agents using **Codex + Ralph loops**.

It assumes you are using the Hospo‑OS artifact standard described in:
- `docs/AGENT_DELIVERY_STANDARD.md`
- decisions **D-030 / D-031** and later

---

## 1) What you need before you start

### Required artifacts per agent
For a given agent `<agent_id>`, you must have:

1) PRD Spec (implementation contract)
- `prds/prd_<agent_id>.json` (pointer) → points to the latest versioned PRD spec

2) Build Plan (executable story map)
- `build_plans/build_plan_<agent_id>_vX.Y.json`

3) Ralph PRD (Ralph loops input)
- `ralph/prd_<agent_id>_vX.Y.json`

### Canonical configuration schemas
- Tenant config schema pointer: `docs/schemas/tenant_config.schema.latest.json`
- Site config schema pointer: `docs/schemas/site_config.schema.latest.json`
- Agent-specific config schema pointer(s), if any:
  - e.g. `docs/schemas/margin_guardian_config.schema.latest.json`

### Non‑negotiable platform rules
Before building, read:
- `docs/system_contracts.md`
- `docs/security_privacy.md`
- `docs/rbac_matrix.md`
- `docs/notifications_policy.md`

---

## 2) The build loop (high level)

### Step 0 — Choose the agent and the “latest” PRD version
- Open `prds/prd_<agent_id>.json`
- Note the `latest` version file (e.g. `prds/prd_margin_guardian_v0.4.1.json`)
- Use the same version for the Build Plan and Ralph PRD when available.

### Step 1 — Start a new branch
Use the branch name in the Ralph PRD (field `branchName`).

### Step 2 — Run Ralph loops story‑by‑story
For each `userStory`:
1) Implement only what the story requires.
2) Add/extend tests for the acceptance criteria.
3) Run the repo validation script (commonly `./scripts/validate.sh`).
4) Commit the changes with the story ID in the commit message (e.g., `MG-006`).

### Step 3 — Enforce “contract correctness”
At all times:
- Do not change behaviour by “guessing” missing requirements.
- If something is missing or ambiguous, either:
  - implement the safe default described in the PRD, or
  - add a config field (schema + default + decision log entry), or
  - add an explicit `open_questions` entry to the PRD and STOP shipping that capability without an operator-safe fallback.

### Step 4 — Cleanroom gate
Before calling an agent “production-ready”, it must pass the cleanroom gate described in:
- the agent PRD (`test_plan.cleanroom_gate`)
- `docs/requirements_traceability.md`

---

## 3) What “production ready” means in Hospo‑OS

An agent is production ready only if:

### Functional
- It triggers correctly (event + scheduled + manual paths).
- It produces deterministic outputs (calculations) and only uses LLMs where permitted.
- Every alert/task includes a full evidence bundle (no “go look in the dashboard”).

### Safety & governance
- RBAC is enforced (site isolation).
- Approval gating is enforced for sensitive actions.
- Audit logging exists for:
  - ingestion
  - computations
  - approvals
  - notifications

### Reliability
- Retries are implemented for transient failures.
- Idempotency keys prevent duplicate tasks/alerts.
- Observability exists (structured logs + run records).

### Cost control
- LLM calls are threshold-gated and token usage is logged per tenant.

---

## 4) What to do if real-world data doesn’t match fixtures

This is expected.

Rule:
- Do NOT “wing it” in code.

Instead:
1) Capture the delta as a new fixture.
2) Update the connector contract (PRD `data_contracts.connectors`).
3) Add a new story (or expand the relevant story) in the Build Plan.
4) Update requirements traceability.

---

## 5) Margin Guardian build quickstart (example)

Artifacts:
- `prds/prd_margin_guardian.json` → latest `prds/prd_margin_guardian_v0.4.1.json`
- `build_plans/build_plan_margin_guardian_v0.4.1.json`
- `ralph/prd_margin_guardian_v0.4.1.json`

Config pointers:
- `docs/schemas/tenant_config.schema.latest.json`
- `docs/schemas/site_config.schema.latest.json`
- `docs/schemas/margin_guardian_config.schema.latest.json`

Start with ingestion + data quality + pack generation first:
- Stocktake ingestion → variance ingestion → anomaly + recipe checks → weekly pack output
Then add:
- price creep + mapping queue
Then add:
- menu engineering + LLM summaries

---

## 6) If you’re starting a new agent (PRD work)

Use:
- `docs/new_chat_starter_v3.md`
