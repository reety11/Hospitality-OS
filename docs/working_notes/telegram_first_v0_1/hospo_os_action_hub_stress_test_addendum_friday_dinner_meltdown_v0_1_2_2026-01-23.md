# Action Hub — Stress Test Addendum: “Friday Dinner Meltdown” (v0.1.2 draft)  
**Date:** 2026‑01‑23  
**Applies to:** Action Hub Workflow Contract v0.1.1  
**Purpose:** Run a realistic high-noise scenario end-to-end, identify gaps, and record refinements (append-only).

---

## 1) Scenario setup (single site, Friday Dinner)

**Site:** Soho  
**Service:** Dinner  
**Report mode:** Split FOH/BOH (FOH by GM, BOH by Head Chef)  
**Shift report submitted:** FOH ✅, BOH ✅ (both before 02:00)

### Follow-ups / Actions section contains 12 bullets
Example bullets (mix of urgency, duplicates, and mixed owners):

1) “Walk-in fridge leaking again — call engineer ASAP.” *(Safety/maintenance risk)*  
2) “Bar ran out of house red by 8pm — reorder / review par.” *(BAR / procurement)*  
3) “Brakes delivery short 10 chickens — chase credit note.” *(Supplier + finance dispute)*  
4) “Two tables complained about slow mains — review pass timing.” *(BOH/ops)*  
5) “Dishwasher kept tripping electrics — needs attention.” *(Maintenance; kitchen equipment)*  
6) “FOH ran out of polish cloths — order more.” *(Non-food procurement)*  
7) “Walk-in leaking — floor slippery near prep.” *(Duplicate of #1; safety phrasing)*  
8) “Keg delivery late — speak to supplier.” *(BAR supplier)*  
9) “Chef called in sick tomorrow — need cover.” *(BOH staffing; near-term)*  
10) “Menu shoot prep next week — confirm dishes + schedule.” *(Multi-step; project-like)*  
11) “Customer refund requested for overcooked steak.” *(FOH incident; possible finance)*  
12) “Walk-in temp seemed high — check logs.” *(Duplicate-ish; related to #1)*

Constraints:
- We must not flood triagers with 12 separate cards.
- Safety must not be suppressed.
- Beverage supplier issues go to GM; BOH staffing and kitchen equipment go to Head Chef.

---

## 2) Expected system behaviour (end-to-end)

### 2.1 Extraction input boundary (deterministic-first)
Candidate extraction reads **only the Follow-ups / Actions** section for nightly actions (per prior decision).

### 2.2 Step A — Normalise bullets
- Split into bullets deterministically (line breaks / numbering).
- Trim whitespace, preserve original text as evidence.

### 2.3 Step B — Detect safety items (bypass cap)
Rules:
- If bullet includes “slippery”, “hazard”, “unsafe”, “leaking”, “injury”, “allergen” or category=Compliance/Safety with severity=safety_risk:
  - flag as **SAFETY_BYPASS = true**
  - assign category = Compliance/Safety or Maintenance (but still safety-severity)
  - mark priority suggestion = URGENT (suggestion only)

In this scenario:
- #1 and #7 and #12 likely qualify as safety-related; at least one should be SAFETY_BYPASS.

### 2.4 Step C — De-duplicate within the same report (reduce spam)
**New refinement (needed):** before applying the “top 5” cap, collapse near-duplicates within the same report instance.

Deterministic approach (v0.1):
- Normalise text (lowercase, remove punctuation).
- Consider two bullets duplicates if they share a high-overlap key phrase set, e.g.:
  - “walk-in”, “leak”, “fridge”, “slippery”, “temp high”
- If duplicates found:
  - Keep one “primary bullet”
  - Attach other duplicates as supporting evidence lines to the same candidate

Outcome in this scenario:
- Combine #1, #7, #12 into **one** “Walk-in issue” candidate with 3 evidence quotes.

### 2.5 Step D — Score and select “top N” (cap)
Apply cap logic:
- `max_candidates_per_shift_report_instance = 5`
- safety bypass items are created regardless of cap
- everything else goes into overflow

After de-dupe, we might have ~10 unique follow-ups.

**Expected created candidates:**
1) **Safety/Maintenance:** Walk-in leaking/slippery/temp high (bypass cap)
2) **Maintenance (kitchen equipment):** Dishwasher tripping electrics
3) **Staffing (BOH):** Chef sick tomorrow — cover
4) **Supplier (finance dispute):** Brakes short delivery — chase credit note
5) **BAR supplier:** Keg delivery late — speak to supplier
Plus:
- **Overflow candidate** containing remaining bullets:
  - bar ran out of wine, cloths order, slow mains review, menu shoot prep, refund request

> Note: “BAR ran out of house red” is important but could land in overflow depending on scoring. If you’d rather prioritise it over “keg late”, adjust scoring weights (config).

### 2.6 Step E — Assign workstream + flags for routing
For each candidate, set:
- `workstream` (FOH/BOH/BAR/FINANCE/…)
- `finance_flag` if credit/invoice language detected
- `kitchen_equipment=true` when relevant
- `stock_type` where relevant

Expected assignments:
- Walk-in leaking → workstream=BOH, kitchen_equipment=true, safety_risk=true
- Dishwasher tripping electrics → BOH, kitchen_equipment=true
- Chef sick tomorrow → BOH
- Brakes short delivery — chase credit note → BOH + finance_flag=true
- Keg delivery late → BAR
- Overflow → UNKNOWN (or inferred per bullet inside)

### 2.7 Step F — Route to triage queues (GM vs Head Chef)
Using your agreed defaults:
- BOH staffing → **Head Chef triage**
- kitchen equipment maintenance → **Head Chef triage**
- supplier finance disputes → **GM triage**
- BAR → **GM triage**
- non-food procurement → **GM triage**
- overflow: route by bullet when triaged; initial overflow card goes to **GM** by default (safe)

So in this scenario:
- **Head Chef triage inbox** receives:
  - Walk-in safety candidate
  - Dishwasher electrics candidate
  - BOH staffing cover candidate
- **GM triage inbox** receives:
  - Brakes credit note candidate
  - Keg delivery late candidate
  - Overflow candidate (+ possibly refund-related candidate if extracted)

### 2.8 Step G — Telegram triage UX (what triagers see)
Each triager sees a DM “Triage Queue” card per candidate:

Card includes:
- Title draft
- Category + workstream
- Evidence quote(s) (including duplicates as additional quotes)
- Attachments indicator 📎 (if shift report attached a photo)
Buttons:
- Create task
- Edit
- Snooze
- Dismiss
- Ask clarification

**Safety candidate special UX**
- Badge: “SAFETY RISK”
- Button order emphasises: Create task / Acknowledge / View evidence
- Optional: require the triager to pick **due date** (can’t be “no due date” for safety-risk; see refinements)

### 2.9 Step H — Tasks created and assigned
Example outcomes:
- Head Chef creates task: “Call engineer — walk-in leak” due tomorrow 10:00, attaches photo, checklist:
  - Put wet floor sign
  - Move stock to backup fridge
  - Log temp
- Head Chef creates task: “Arrange BOH cover for Saturday” due today 22:00
- GM creates task: “Chase Brakes credit note” due next business day, evidence = email/shift report bullet
- GM creates task: “Speak to keg supplier re late delivery” check-in next week (if no hard due date)

### 2.10 Step I — Reassignment request (“Not mine”)
If GM assigns “keg delivery late” to Head Chef by mistake:
- Head Chef taps **Request reassignment**
- Provides reason: “Beverage supplier issue — should sit with GM”
- Request routes to GM (task requester/creator) and is recorded.

**Refinement:** while reassignment request is OPEN:
- task reminders to the disputed assignee are paused (optional default = YES)
- GM gets a DM prompt to resolve within 24h (config)
- If GM ignores it, escalate to GM again (and optionally Ops Manager if configured)

---

## 3) Gaps discovered + refinements required (v0.1.2)

### Gap 1 — Duplicate bullets create duplicate candidates
**Fix:** add “De-dupe within same report instance” step before capping (Section 2.4).

Config knobs:
- dedupe_enabled (default true)
- dedupe_similarity_threshold (default conservative)
- dedupe_window_scope = “within report instance” (v0.1)

### Gap 2 — Safety items need stronger handling than normal candidates
**Fix:** safety-risk candidates must:
- bypass cap (already defined)
- be clearly labelled
- ideally require due date on task creation (no “no due date” for safety items)

Config knobs:
- safety_bypass_enabled (default true)
- safety_requires_due_date_on_task (default true)
- safety_ack_timeout_hours (optional; default 12) → if not triaged/created, send a single escalation DM

### Gap 3 — Overflow candidate usability
**Fix:** overflow candidate must be easy to convert into tasks without rewriting everything.

v0.1 behaviour:
- overflow candidate description lists bullets
- triager can “Create task” and copy/paste a bullet into title

v0.1.3+ enhancement (optional):
- render each overflow bullet with a “Create task from this bullet” button.

Config knobs:
- overflow_enabled (default true)
- overflow_route_to (default GM)

### Gap 4 — BAR vs BOH routing needs user override in 1 tap
**Fix:** triage card includes “Area” buttons (FOH/BOH/BAR/Finance/Facilities) to override quickly.

Config:
- ask_area_on_confirm_for_high_intent (default true)
- allow_area_override_in_triage (default true)

### Gap 5 — Bundling is essential for “project-like” follow-ups
Menu shoot prep is one job with steps.

**Fix:** bundling rule should trigger a candidate like:
- “Menu shoot prep next week” with checklist suggestions
- rather than 4–5 separate tasks

Config:
- bundling_enabled (default true)
- bundling_trigger_min_bullets (default 3)
- bundling_similarity_rules (keywords/entities)

### Gap 6 — “Request reassignment” needs SLA so it doesn’t stall work
**Fix:** reassignment requests should have:
- routed authority
- reminder/escalation if unresolved

Config:
- reassignment_pause_reminders_for_assignee (default true)
- reassignment_resolution_sla_hours (default 24)

---

## 4) What we learned (simple)

- The **cap of 5** is workable *only if* we also de-dupe and provide overflow.
- Safety items need special handling (label + due-date requirement + escalation).
- Workstream/area buttons keep routing sane without heavy friction.
- Bundling prevents “one incident = 7 tasks” chaos.

---

## 5) Implementation check-list (what must be added/updated)

1) Add de-dupe step within report instance (before cap selection).
2) Add safety candidate “badge” + due-date requirement on task creation.
3) Ensure overflow candidate always created when > cap (after de-dupe).
4) Add area override buttons in triage cards.
5) Add reassignment SLA reminders.
6) Ensure attachments from shift report link through to candidate/task.

---

*End of stress test addendum.*
