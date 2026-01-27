# Codex Execution Runbook — Hospo‑OS v0.1.4 (Telegram‑First)
**Date:** 2026‑01‑27  
**Audience:** Codex (coding agent)  
**Goal:** Implement a production‑lean v0.1 of Hospo‑OS where **Telegram is the primary interaction UI** for site teams, with a minimal mobile‑first web control plane where required.

This repo currently contains **contracts and plans**, not code. Implement strictly from the canonical artifacts and **do not drift**.

---


## Patch summary (v0.1.4)
- **Action Hub**: PRD latest → `prds/prd_action_hub_v0.2.2.json`; build plan latest → `build_plans/build_plan_action_hub_v0.2.2.json`.
  - Adds Alerts Inbox workflow, **Undo + History links**, **P1 unread alert reminder** policy, and **draft TTL expiry**.
- **Cadence Engine**: PRD latest → `prds/prd_cadence_engine_v0.1.2.json`; build plan latest → `build_plans/build_plan_cadence_engine_v0.1.2.json`.
  - Adds voice caps (default 60s), final review granular edit + bounded re-record.
- **Onboarding**: PRD latest → `prds/prd_onboarding_v0.1.2.json`; build plan latest → `build_plans/build_plan_onboarding_v0.1.2.json`.
  - Adds Provider **SuperAdmin** onboarding status view.
- **Schemas**:
  - `docs/schemas/action_hub_config.schema.latest.json` now reflects v0.4 (alerts reminder + draft TTL knobs).
  - `docs/schemas/cadence_engine_config.schema.latest.json` now points to v0.2 (voice caps + re-record knobs).
- **Decisions**: Added D-070..D-076 (history/undo, P1 reminders, draft TTL, voice caps, SuperAdmin view, shift report→task deep links).

---

**Scope note:** v0.1 pilots are **Telegram-first** (decisions_log D-050). Ignore historical WhatsApp references in older docs unless a newer addendum explicitly reintroduces them.

## 0) Canonical rules (non‑negotiable)
1) **Update‑never‑overwrite**
   - Do **not** edit prior versioned PRDs/build plans/schemas.
   - If you must change a spec or schema: create a new versioned file (e.g. `..._v0.2.1.json`) and update the `*.latest.json` pointer (or PRD pointer) accordingly.

2) **Config is canonical**
   - Any numeric threshold/limit/timer/cap lives in config schemas:
     - `docs/schemas/tenant_config.schema.latest.json`
     - `docs/schemas/site_config.schema.latest.json`
     - agent config schema pointers (e.g. `docs/schemas/action_hub_config.schema.latest.json`)
   - Code reads config; **no hardcoded “golden rules”**.

3) **Deterministic first**
   - Calculations and state transitions are deterministic and auditable (BigQuery/SQL + explicit state machines).
   - LLMs only for **strictly‑schema’d** extraction/summary, and only when gated by config.

4) **Humans in the loop**
   - **Default**: tasks/candidates created from unstructured text require a human confirmation step (Telegram DM inline buttons).

5) **Telegram-first UX rules**
   - DM-first for tasks/triage/reminders.
   - Group chats only for workflows designed for groups (e.g. shift report claim prompt) and optional minimal acknowledgements.
   - Lists (`/mytasks`, `/triage`) use **editable messages** with pagination buttons.

---

## 1) “Source of truth” files to implement from
Codex must read these before writing code:

### Platform rules
- `docs/system_contracts.md`
- `docs/notifications_policy.md`
- `docs/rbac_matrix.md`
- `docs/security_privacy.md`
- `docs/event_taxonomy.md`
- `docs/CODEX_RALPH_BUILD_RUNBOOK.md`
- `docs/decisions_log.md` (decisions win if contradictions exist)

### Schema pointers (validate against these)
- `docs/schemas/tenant_config.schema.latest.json` (currently v0.9)
- `docs/schemas/site_config.schema.latest.json` (currently v0.9)
- `docs/schemas/virtual_controller_config.schema.latest.json` (read-only Xero + overhead thresholds)

### Agent PRDs (use pointers)
- `prds/prd_action_hub.json` → `prds/prd_action_hub_v0.2.json`
- `prds/prd_cadence_engine.json` → `prds/prd_cadence_engine_v0.1.1.json`
- `prds/prd_onboarding.json` → `prds/prd_onboarding_v0.1.1.json`
- `prds/prd_org_memory.json` → `prds/prd_org_memory_v0.1.1.json`

- `prds/prd_virtual_controller.json` → `prds/prd_virtual_controller_v0.1.json`


### Build plans (execute story‑by‑story)
- `build_plans/build_plan_action_hub_v0.2.json`
- `build_plans/build_plan_cadence_engine_v0.1.1.json`
- `build_plans/build_plan_onboarding_v0.1.1.json`
- `build_plans/build_plan_org_memory_v0.1.1.json`

- `build_plans/build_plan_virtual_controller_v0.1.json`


### Important note about `PRDs/` vs `prds/`
This repo contains both `PRDs/` and `prds/`. Treat:
- ✅ `prds/` (lowercase) as canonical (D‑030 standard + pointers)
- ⛔ `PRDs/` as legacy/reference only (do not modify, do not add new work there)


### Finance note (avoid drift)
- The folder `PRDs/` contains legacy story-style specs (e.g. `PRDs/prd_financial_controller.json`).
- Treat **only** `prds/` (lowercase) pointers as canonical contracts (per this runbook).


---

## 2) Implementation strategy (keep it simple, but correct)

### 2.1 Single Cloud Run service (recommended for v0.1)
Implement **one** FastAPI service (one deployable) that contains:
- a shared Telegram webhook endpoint (one bot token ⇒ one webhook)
- agent routers/modules (action_hub, cadence_engine, onboarding, org_memory)
- shared platform libs (config, RBAC, BQ, GCS, audit/event log, Gemini client, cost metering)

This avoids the “multiple webhook endpoints” problem and keeps operational complexity low for a solo developer.

### 2.2 Shared Telegram adapter
Build a single Telegram adapter that:
- verifies a secret token/header for webhook calls
- persists raw updates to GCS (immutable)
- emits `telegram.*` events (or writes an event_log row) with idempotency_key
- dispatches the update to the correct agent handler by:
  - command (`/mytasks`, `/triage`, `/start`, `/ask`, etc.)
  - callback payload prefix (e.g. `AH:` vs `CE:` vs `OM:`)
  - message context (bot tagged in group chat ⇒ Action Hub capture)

**Idempotency:** dedupe by `(provider='telegram', update_id)` and by `(provider_message_id)` as specified in PRDs.

### 2.3 Storage (canonical)
Per `docs/tech_stack.md` and decisions, v0.1 uses:
- BigQuery **dataset-per-tenant** as canonical structured store.
- GCS as raw zone (Telegram updates, email MIME, attachments, audio).
- Vector store may be implemented using BigQuery vector (or compatible store per PRD).

---

## 3) Repo scaffold Codex must create (proposed)
Create a Python 3.11 project with:

```
hospo_os/
  common/
    config_loader.py
    schema_validate.py
    rbac.py
    audit_log.py
    event_log.py
    bq.py
    gcs.py
    idempotency.py
    gemini.py
    cost_metering.py
    telegram/
      webhook.py
      dispatcher.py
      keyboards.py
      render.py
  action_hub/
  cadence_engine/
  onboarding/
  org_memory/
api/
  main.py   (FastAPI app)
scripts/
  validate.sh
  apply_bq_migrations.py
  bootstrap_dev_tenant.py
tests/
  fixtures/
  contract/
  e2e/
Dockerfile
pyproject.toml
```

### Required scripts
- `./scripts/validate.sh` must exist and be used by **every** build plan acceptance check.
- It must run at minimum:
  - lint (ruff or equivalent)
  - unit tests (pytest)
  - schema validation of example configs against `*.latest.json` pointers
  - PRD pointer validation (each `prds/prd_*.json` pointer resolves to an existing versioned file)

---

## 4) Execution order (vertical slices → then expand)
Implement in this order to get a working paid‑pilot system fast.

### Milestone M0 — Platform scaffold + validation harness
**Stories:** AH‑001 (and shared platform setup)  
**Output:** FastAPI runs locally, `/healthz` works, `./scripts/validate.sh` passes, and schema pointer validation runs.

### Milestone M1 — Action Hub “task loop” (Telegram → task → complete)
**Stories (minimum):**
- AH‑003 (BQ tables for drafts + messaging bindings)
- AH‑004 (config loader + effective policy)
- AH‑005 (Telegram webhook ingest: raw→GCS + normalise ah_source_messages)
- AH‑006 (/bind for chat→site binding; RBAC enforced)
- AH‑007 (LLM extraction → draft Task Card, strict schema + cost logging)
- AH‑008 (DM confirm/edit/cancel; optional minimal group ack)
- AH‑009 (/mytasks paginated + inline actions; request reassign)
- AH‑010 (attachments saved to GCS, surfaced as 📎)

**Definition of Done (demo on a phone):**
1) In a bound site group, a manager tags the bot with “fridge leaking, call engineer tomorrow”.
2) Bot DMs the tagger a Task Card draft → tagger taps **Confirm**.
3) Assignee receives task DM with inline buttons.
4) Assignee runs `/mytasks` → sees the task → taps **Complete**.
5) Task state is visible in BigQuery and audit log entries exist.

### Milestone M2 — Cadence shift report → follow-ups → candidates → triage → tasks
**Stories (minimum):**
- CE‑005..CE‑009 (shift prompt, claim, modules, voice async STT, submit)
- AH‑012 (consume shift_report followups and create candidates with caps/overflow)
- AH‑011 (/triage DM flows)

**Definition of Done:**
- A shift report is claimed in the group, filled in DM, submitted.
- Follow‑ups produce Task Candidates only (default).
- GM/Head Chef can run `/triage` and Accept→Task.

### Milestone M3 — Email‑to‑task (forwarded email → DM confirm → task)
**IMPORTANT:** This is in the Action Hub PRD but **not explicitly listed** as a build‑plan story.  
Do one of the following (preferred = A):

A) Create `build_plans/build_plan_action_hub_v0.2.1.json` adding story **AH‑015**: inbound email capture. Update nothing else except pointers if needed (update‑never‑overwrite).  
B) Implement as an “untracked story” but still add tests + docs traceability (less ideal).

**Must behaviour (from PRD):**
- Accept an inbound email webhook (multipart or raw MIME), verify signature.
- Store raw email + attachments to GCS.
- Normalise into `ah_source_messages` with provider='email'.
- Create `ah_task_drafts` row pending confirmation.
- DM confirmer a Task Card draft with Confirm/Edit/Cancel.

### Milestone M4 — Onboarding gate (repeatable client setup)
Implement the onboarding stories needed for real pilots:
- ONB‑005 (/start role/site mapping)
- ONB‑006 (group binding + permission validation)
- ONB‑007 (connector auth/health framework)
- ONB‑010 (cleanroom gate runner)
- ONB‑011 (activation + config pinning)

### Milestone M5 — Org Memory v0.1 (evidence‑only SOP/ops search)
Implement OM‑004..OM‑010 at least:
- ingestion + chunking + embeddings with caps
- `/ask` Telegram DM flow with citations
- “Create task from answer” handoff to Action Hub draft

### Milestone M6 — “Prove it works” dashboard endpoints
Implement Action Hub metrics endpoint (AH‑014) + Cadence completion metrics (CE‑013).  
Keep UI minimal: JSON endpoints + simple mobile page is enough.


### Milestone M7 — Virtual Controller + Overhead Sentinel (read-only Xero; Telegram-first outputs via Action Hub)
**Pre-req:** M4 Onboarding Gate is working (connectors framework + config pinning), and M1/M2 loops exist (Action Hub tasks/candidates).

**Stories (use build plan order):**
- Implement stories in `build_plans/build_plan_virtual_controller_v0.1.json` in sequence, with this priority:
  1) Xero read-only connector scaffold and snapshot persistence
  2) Deterministic supplier normalisation + categorisation (and provider-led clarification loop)
  3) Overhead anomaly detection (thresholded; produces candidates/tasks with evidence)
  4) VAT/cashflow reminders only if configured (advisory; no filings/payments)

**Definition of Done:**
- Xero connection pulls 12 months into canonical tables (fixtures in tests; live in pilot)
- A weekly overhead sentinel run produces deterministic anomaly flags (config-thresholded)
- Outputs integrate into Action Hub as:
  - TaskCandidates and/or ClarificationRequests routed to GM/Owner per routing rules
- No write-backs to Xero in v0.1


---

## 5) Critical technical constraints Codex must respect

### 5.1 Telegram: one bot token, one webhook
Telegram only supports one active webhook per bot token. Therefore:
- Implement **one** webhook endpoint in the FastAPI app.
- Dispatch internally to agent handlers.
- Prefix callback payloads to route safely:
  - `AH:` for Action Hub buttons
  - `CE:` for Cadence buttons
  - `OM:` for Org Memory buttons
  - `ONB:` for onboarding buttons

### 5.2 RBAC must be enforced early
Before allowing `/bind` or triage/task admin:
- Require Telegram user→role binding exists (stored in `messaging_role_bindings` or equivalent).
- For dev bootstrap, allow a temporary config list of admin Telegram IDs, but make it explicit and removable.

### 5.3 Evidence bundles everywhere
Tasks, candidates, and shift reports must carry evidence pointers:
- BQ row refs and/or query job refs
- GCS URIs for raw telegram updates, email MIME, attachments, audio

Use `docs/schemas/evidence_bundle.schema.json`.

### 5.4 Idempotency everywhere
- Webhook retries are normal.
- Use idempotency keys per PRD and `docs/event_taxonomy.md`.
- BigQuery writes should use MERGE patterns keyed by the PRD primary keys.

### 5.5 Cost metering
- Every LLM call logs:
  - tenant_id, agent_id, purpose
  - tokens in/out
  - latency
  - model name
- Every STT call logs duration seconds + spend counters
- Hard caps enforced by config (hard stop when exceeded)

---

### 5.6 Telegram auth baseline (must-have for v0.1 pilots)
- Do not allow “self-serve” onboarding where a random Telegram user picks a tenant/site/role.
- Implement invite-token binding (/start payload) per `prds/prd_onboarding.json` (v0.1.1).
- Ignore or respond non-sensitively to non-whitelisted users in group chats.

### 5.7 Telegram message size limits
- Telegram has strict message limits (e.g., 4096 chars). Implement a shared TelegramMessageBuilder that paginates or truncates safely.
- Add oversize fixtures (invoice summaries, digests, long task lists).

### 5.8 LLM schema repair loops
- Any LLM JSON output must be schema-validated.
- On validation failure, run bounded repair retries using `tenant_config.llm_runtime.max_json_repair_attempts`.

### 5.9 Signed URLs + media persistence
- Immediately download Telegram attachments/voice notes to GCS.
- Store only `gs://` URIs in BigQuery.
- Generate signed URLs on demand with TTL from `tenant_config.storage_security.signed_url_ttl_seconds`.

### 5.10 Quiet hours enforcement
- Implement a deterministic notifier that respects `tenant_config.notification_policy` with optional `site_config.notification_policy` overrides.
- Queue non-bypass severities during quiet hours and deliver at digest/send window.

## 6) Test plan Codex must implement (minimum)
### 6.1 Contract tests (required)
- Schema pointer validation: every `*.latest.json` file points to an existing schema and is valid JSON.
- Example configs validate against latest schemas.
- BigQuery table migrations produce tables with required fields (can be validated by parsing DDL or by integration tests against a dev BQ project).

### 6.2 Telegram fixture tests (required)
Use captured Telegram update fixtures:
- tag bot in group
- callback query confirm
- `/mytasks`
- `/triage`
- voice note upload (cadence)

### 6.3 Cleanroom gate (required before pilot)
Implement a deterministic cleanroom gate script that:
- bootstraps a synthetic tenant dataset
- runs core flows using fixtures
- asserts expected BQ rows exist
- outputs a JSON report (stored in GCS) and prints summary

---

## 7) Deliverables checklist for Codex (what “done” means)
By the end of Milestones M0–M2 you must be able to demo:

- ✅ Telegram tag → DM confirm → task created
- ✅ `/mytasks` paginated editable message works
- ✅ task actions (complete/update/blocked/snooze/reassign request)
- ✅ shift report claim prompt → DM completion → submit
- ✅ follow-ups → candidates with caps/overflow
- ✅ `/triage` accept → task created
- ✅ attachments saved to GCS and visible in Telegram cards
- ✅ validate.sh passes
- ✅ audit + event logs exist

---

## 8) What NOT to do (common failure modes)
- Do not add “smart” behaviour that isn’t in PRDs.
- Do not use the LLM to query BigQuery.
- Do not store entire group chat history “just in case”.
- Do not spam group chats; DM-first.
- Do not implement multiple Telegram bots unless explicitly requested later.

---

## 9) Start instructions (Codex)
1) Create the code scaffold and validation harness (M0).
2) Implement Action Hub M1 stories in order.
3) Keep commits small and reference story IDs in commit messages (e.g. `AH-005 Telegram webhook ingest`).
4) Only after M1 demo passes, start M2.

**If any requirement feels missing or ambiguous:**  
- implement the safest default described in PRDs, OR  
- add a config field + schema bump + decision log entry (new version), OR  
- add an explicit open question and stop shipping that feature until resolved.

---

*End of runbook.*
