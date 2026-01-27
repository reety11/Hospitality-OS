# Action Hub — Candidate Caps & Overflow Handling (v0.1) Addendum (2026-01-23)

This addendum defines default **candidate volume controls** for Action Hub v0.1, focused on:
- preventing triage overload
- preserving evidence (no “lost” follow-ups)
- keeping behaviour deterministic and configurable

Primary driver: Shift Report **Follow-ups / Actions** section.

---

## 1) Design principles

1) **Don’t spam triagers** — triage must remain lightweight for GM/Head Chef.
2) **Don’t lose information** — overflow must remain visible and searchable.
3) **Deterministic first** — selection/capping rules must not depend on LLM.
4) **Safety/compliance bypass** — never suppress safety items.

---

## 2) Default caps (v0.1)

### 2.1 Per shift report instance cap
Default:
- `max_candidates_per_shift_report_instance = 5`

Meaning:
- per site × per service × per date, Action Hub will create up to 5 TaskCandidates from the Follow-ups / Actions section.

### 2.2 Safety/compliance bypass
If an extracted follow-up is categorised as **Compliance/Safety** and flagged as `severity=safety_risk`:
- it bypasses the cap
- it is always created as an explicit candidate

---

## 3) Overflow behaviour (no loss)

If the Follow-ups / Actions section contains more actionable bullets than the cap:

1) Create candidates for the “top” items up to the cap (see scoring rules).
2) Create **one additional “Overflow candidate”** containing the remaining bullets, with:
   - status = new
   - category = Admin/Misc (or “Overflow” internal label)
   - description includes remaining bullets as evidence
   - a banner: “Overflow — review remaining follow-ups”
3) The triager can convert any overflow bullet into a task with 1 tap inside the overflow candidate card (future enhancement; optional v0.1).

---

## 4) Deterministic selection / prioritisation rules

To decide which items become the “top 5”, apply deterministic scoring:

### 4.1 Priority signals (examples)
- Explicit urgency/deadlines:
  - “today”, “tomorrow”, “by Friday”, “ASAP”
- Safety / compliance language:
  - “unsafe”, “hazard”, “allergen”, “injury”
- Operational severity:
  - “broken”, “leak”, “fridge down”, “no hot water”
- Strong obligation verbs:
  - “must”, “need to”, “call”, “fix”, “book”, “chase”, “order”

### 4.2 Category severity ordering (tie-breaker)
If category inference is available (deterministic hints + LLM suggestion):
1) Compliance/Safety
2) Maintenance/Facilities
3) Supplier/Delivery
4) Procurement/Stock
5) Staffing/People
6) Guest incident
7) Marketing/Admin/Misc

### 4.3 LLM usage boundary
LLM may still draft text and suggest category/owner, but the **cap selection** must rely on:
- deterministic keyword scoring
- and the tie-breaker ordering above

---

## 5) Bundling into a single task + checklist (recommended pattern)

When Follow-ups contain multiple related items that appear to be part of one “job”:
- Prefer creating **one candidate** with a checklist draft rather than many candidates.

Bundling triggers (deterministic best-effort):
- repeated same entity/supplier name
- repeated same noun phrase (e.g., “menu shoot”, “walk-in”)
- repeated same category and workstream

Bundled candidate should include:
- parent task title draft (theme)
- checklist suggestions (bullets)
- evidence quotes from the follow-ups

Triager can then create one task with a checklist, keeping workload manageable.

---

## 6) Config plan (tenant defaults + per-site overrides)

All caps and overflow behaviours must be configurable:

### 6.1 Tenant defaults
`tenant_config.agents.action_hub.candidate_caps.shift_report`
- `max_per_instance` (default 5)
- `bypass_categories` (default includes Compliance/Safety)
- `overflow_enabled` (default true)
- `bundling_enabled` (default true)

### 6.2 Per-site overrides
`site_config.agents.action_hub.candidate_caps.shift_report`
- same fields for edge cases (e.g., a site that wants to capture more detail).

---

## 7) Metrics to prove value and detect overload (ties to dashboard)

Track:
- candidates created per site/service/day
- % candidates triaged within 24h
- conversion rate candidates → tasks
- overflow candidate frequency
- median time-to-triage
- median time-to-complete tasks created from shift reports

Overload warning heuristic (non-blocking):
- if a triager receives >10 new candidates/day consistently, recommend template simplification and/or bundling.

---

*End of addendum.*
