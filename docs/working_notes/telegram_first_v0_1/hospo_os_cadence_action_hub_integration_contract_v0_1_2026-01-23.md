# Cadence ↔ Action Hub Integration Contract (v0.1) — Shift Reports → Candidates/Tasks  
**Date:** 2026‑01‑23  
**Status:** Working contract (Telegram-first v0.1 scope)

This document defines the **interface and processing rules** between:
- **Cadence Engine** (Shift Reports)
- **Action Hub** (TaskCandidates → Tasks)

Goal: make the handoff deterministic and drift-proof so a coding LLM can implement without guessing.

---

## 1) Why this contract exists (plain English)

Shift reports only create value if:
1) the report is captured quickly (Cadence),
2) follow-ups don’t get lost (Action Hub),
3) work is routed to the right internal person (GM vs Head Chef),
4) evidence (what was said/seen) is preserved.

This contract specifies **exactly what data Cadence sends** and **exactly how Action Hub turns it into candidates**.

---

## 2) Key agreed behaviours (from earlier decisions)

- Shift reports always include a **Follow-ups / Actions** section (M0).
- Nightly candidate extraction for shift reports focuses on **Follow-ups / Actions**.
- Default **cap**: max **5** TaskCandidates per shift report instance (site × service × date),
  - with **Safety bypass** (never suppressed),
  - plus an **Overflow candidate** so nothing is lost.
- **De-dupe within the report instance** happens **before** applying caps.
- Triagers are internal (provider does not triage BAU).
- Workstream-aware routing:
  - BOH staffing + kitchen equipment → Head Chef triage
  - BAR → GM triage
  - supplier credit note/invoice disputes → GM triage

All thresholds are config knobs, not prose.

---

## 3) Entities & IDs (must be consistent across modules)

### 3.1 ShiftReportInstance (Cadence)
Unique key:
- `shift_report_instance_id`

Uniqueness constraint:
- (tenant_id, site_id, service_id, service_date) is unique.

### 3.2 ShiftReportSection (Cadence)
Unique key:
- `shift_report_section_id`
- Belongs to one instance.

### 3.3 FollowupBullet (Cadence)
Each follow-up/action bullet extracted from M0 is stored as a bullet record:
- `followup_bullet_id` (stable ID; never reused)
- bullet belongs to (shift_report_instance_id, shift_report_section_id)

### 3.4 TaskCandidate/Task (Action Hub)
- `candidate_id`, `task_id` are Action Hub IDs.
- Action Hub must store a back-reference toCA:
  - `source_type = SHIFT_REPORT_FOLLOWUP`
  - `source_refs` includes `shift_report_instance_id` and relevant `followup_bullet_id`s.

---

## 4) Timeline & triggers (when does extraction happen?)

We support two phases:

### Phase A — On section submission (near-real time)
When a FOH/BOH section is submitted, Cadence:
- extracts bullets from that section’s Follow-ups/Actions module,
- emits them to Action Hub intake.

Action Hub may create **immediate safety candidates** right away.

### Phase B — On final snapshot (nightly / early morning)
At the **02:00 finalisation** (or shortly after, e.g., 02:05 job):
- Cadence emits the full “finalised follow-ups set” (all bullets from all submitted sections).
- Action Hub runs the full pipeline:
  - de-dupe within instance,
  - bundling,
  - cap + overflow,
  - routing to triagers.

This ensures the cap applies to the *whole* report instance, not per section.

> Why not do everything in Phase A?  
> Because FOH + BOH could each generate 5 candidates and blow up triage. Phase B creates a single controlled set.

---

## 5) The canonical payload Cadence sends to Action Hub

Implementation can be HTTP, Pub/Sub, queue, or internal function call — **payload schema is the contract**.

### 5.1 Envelope: `ShiftReportFollowupsEnvelope`
```json
{
  "schema": "hospo_os.shift_report_followups_envelope.v0_1",
  "tenant_id": "t_123",
  "site_id": "site_soho",
  "service_id": "dinner",
  "service_date_local": "2026-01-23",
  "shift_report_instance_id": "sr_i_abc",
  "event_type": "SECTION_SUBMITTED|FINAL_SNAPSHOT",
  "event_time_utc": "2026-01-23T23:15:02Z",
  "source": {
    "shift_report_section_id": "sr_s_foh_1",
    "section_type": "FOH|BOH|SINGLE",
    "author_user_id": "u_789",
    "submitted_at_utc": "2026-01-23T23:14:55Z"
  },
  "followups": [
    {
      "followup_bullet_id": "fu_001",
      "bullet_index": 1,
      "text": "Walk-in fridge leaking again — call engineer ASAP.",
      "captured_at_utc": "2026-01-23T23:14:40Z",
      "workstream_hint": "FOH|BOH|BAR|UNKNOWN",
      "attachments": [
        {
          "attachment_id": "att_123",
          "source": "SHIFT_REPORT",
          "storage_uri": "gs://.../att_123",
          "filename": "walkin_leak.jpg",
          "mime_type": "image/jpeg",
          "size_bytes": 234234
        }
      ]
    }
  ]
}
```

### 5.2 REQUIRED rules for Cadence payload
- `followup_bullet_id` must be stable (idempotency relies on it).
- `text` must be preserved verbatim (evidence).
- Attachments should be referenced if present.
- `event_type` determines whether Action Hub runs “safety-only” or full pipeline.

---

## 6) Action Hub processing pipeline (deterministic rules)

Action Hub consumes the envelope and writes:
- raw bullet records (for traceability),
- candidates (controlled volume),
- audit events linking candidates to bullets.

### 6.1 Step 1 — Persist raw bullets (always)
Store each bullet as a record:
- (tenant_id, shift_report_instance_id, followup_bullet_id) unique.

If already seen, ignore (idempotent).

### 6.2 Step 2 — Safety detection (deterministic, always)
Determine `safety_risk=true` if bullet contains safety keywords or triager override later.

If `event_type=SECTION_SUBMITTED`:
- create safety candidates immediately (bypass cap),
- link candidate to bullet IDs,
- route to triage using the routing rules.

If `event_type=FINAL_SNAPSHOT`:
- safety items remain bypassed, but they’re also part of the full pipeline.

### 6.3 Step 3 — De-dupe within instance (MUST)
When running the **FINAL_SNAPSHOT** pipeline:
- group bullets within the same shift_report_instance_id that are near-duplicates.
- merged candidate carries multiple `evidence_quotes` and `source_refs` to all bullet IDs.

Config knobs:
- `dedupe_enabled` (default true)
- `dedupe_similarity_threshold` (conservative)
- `dedupe_scope = within_instance` (v0.1)

### 6.4 Step 4 — Bundling into checklist (MUST)
If multiple bullets share a theme (entity/supplier/keyword):
- create one bundled candidate with a checklist draft (bullets become checklist suggestions).

Config knobs:
- `bundling_enabled` (default true)
- `bundling_trigger_min_bullets` (default 3)

### 6.5 Step 5 — Cap + overflow (MUST)
After de-dupe + bundling:
- create up to `max_per_instance` candidates (default 5),
- safety items bypass cap,
- create one overflow candidate containing all remaining bullets as evidence.

Config knobs:
- `max_per_instance` (default 5)
- `overflow_enabled` (default true)

### 6.6 Step 6 — Deterministic “top N” selection
Ranking must be deterministic (not LLM):
- urgency keywords (“ASAP”, “tomorrow”, “by Friday”)
- severity keywords (“broken”, “leak”, “unsafe”)
- category severity ordering tie-breaker
- safety always top priority

---

## 7) Workstream/flags assignment rules (routing realism)

Action Hub assigns:
- `workstream` (FOH/BOH/BAR/FINANCE/...)
- `finance_flag` (credit note/invoice dispute)
- `kitchen_equipment` (walk-in/oven/fridge/dishwasher/etc.)
- `stock_type` best-effort (food/bev/non-food)

Sources of these signals:
1) `workstream_hint` from Cadence (from split report section type, best-effort)
2) deterministic keyword hints
3) optional LLM suggestion (allowed), but triager can override

---

## 8) LLM usage (bounded and budgeted)

LLM may be called to draft:
- title_draft
- short description
- category_suggested
- owner_suggested (only if clearly implied)

**LLM must never:**
- invent due dates,
- create tasks without human confirm (for shift report feed, default is candidates).

Budget control:
- only run LLM for candidates that make it past de-dupe/bundling/cap (plus safety items),
- log tokens/cost per call.

---

## 9) Idempotency, linking and audit

### 9.1 Candidate idempotency keys
For shift report candidates:
- `idempotency_key = shift_report_instance_id + ":" + candidate_group_key`
Where candidate_group_key may be:
- merged bullet hash (for dedupe groups)
- bundle key (for bundled candidate)
- literal "overflow" for overflow candidate

### 9.2 Audit events
Action Hub must emit audit events:
- `candidate_created_from_shift_report`
- includes bullet IDs and evidence quotes used.

---

## 10) Data storage plan (BigQuery / DB contracts)

### 10.1 Cadence tables (minimum)
- `cadence_shift_report_instances`
- `cadence_shift_report_sections`
- `cadence_shift_report_followup_bullets` (one row per followup_bullet_id)

### 10.2 Action Hub tables (minimum)
- `action_hub_task_candidates`
- `action_hub_tasks`
- `action_hub_checklist_items`
- `action_hub_attachments`
- `action_hub_audit_events`
- `action_hub_reassignment_requests`

### 10.3 Join keys
- candidates/tasks store `source_refs.shift_report_instance_id`
- candidates store list of `followup_bullet_id`s used

This allows:
- “show me all tasks created from Friday dinner report”
- “prove system is working” metrics (tasks created/completed vs shift reports submitted)

---

## 11) Test fixtures (clean-room)

Minimum fixtures to implement contract tests:
1) A shift report with:
   - 0 follow-ups → create no candidates
2) A shift report with:
   - 3 follow-ups → create 3 candidates
3) A shift report with:
   - 12 follow-ups including duplicates + one safety
   - expected output:
     - safety bypass candidate created
     - top 5 capped
     - overflow candidate contains remainder
     - duplicates merged
4) A shift report where FOH and BOH each submit follow-ups
   - FINAL_SNAPSHOT produces a single capped set across both.

---

## 12) Config knobs (canonical locations)

All knobs live under:
- `tenant_config.agents.action_hub`
- per-site override: `site_config.agents.action_hub`

Relevant knobs for this contract:
- dedupe_enabled, dedupe_similarity_threshold
- bundling_enabled, bundling_trigger_min_bullets
- candidate_caps.shift_report.max_per_instance
- candidate_caps.shift_report.overflow_enabled
- safety_bypass_enabled, safety_triage_escalation_hours
- routing rules (category/workstream/flags)

Use schema pointers:
- `docs/schemas/tenant_config.schema.latest.json`
- `docs/schemas/site_config.schema.latest.json`

---

*End of integration contract.*
