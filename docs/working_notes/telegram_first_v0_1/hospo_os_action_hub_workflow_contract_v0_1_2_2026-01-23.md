# Hospo‑OS — Action Hub Workflow Contract (v0.1.2) — Telegram‑First  
**Date:** 2026‑01‑23  
**Status:** Working contract (v0.1 MUST refinements locked)  
**Supersedes:** Action Hub Workflow Contract v0.1.1

This is the implementation-grade workflow contract for Action Hub **v0.1.2**, incorporating the v0.1 MUST refinements you approved:

**MUST for v0.1**
1) De-dupe within the same shift report instance **before** applying candidate caps  
2) Safety candidate special handling (badge + due date required + escalation)  
3) Overflow candidate creation when caps are exceeded  
4) Workstream/Area override buttons in triage cards  
5) “Request reassignment” SLA reminder + (default) pause reminders while reassignment is open  

All thresholds are **config**, not prose (see Section 12).

---

## 0) What Action Hub is (one sentence)
Action Hub is the **system of record for operational work**: it captures actions from Telegram, Cadence, Finance and Memory, routes them to the right internal triagers, and turns them into **owned tasks** with reminders so nothing gets lost.

---

## 1) Non‑negotiable principles
- **Telegram-first**: DM is primary UI; groups are secondary (visibility only).
- **Humans in loop**: Candidates → triage → tasks, except explicit manager-confirm flows.
- **Deterministic first**: routing + selection rules deterministic; LLM drafts only.
- **Provider not triaging BAU**: clients triage internally.
- **Update-never-overwrite**: append-only audit events.

---

## 2) Key v0.1 decisions (locked)
1) Managers-only can create tasks directly.
2) Bot-tagged messages + email-to-task require 1-tap DM confirmation by the initiating manager to become a Task.
3) No assignee “accept”; instead due-soon acknowledgement + request reassignment.
4) Task updates text-only (voice only for shift reports).
5) DM-only notifications.
6) Attachments supported and preserved as evidence.
7) Shift report candidates capped (default max 5 per instance) with safety bypass + overflow.

---

## 3) Core objects (storage contracts)

### 3.1 TaskCandidate
Required fields:
- candidate_id, tenant_id, site_id, created_at
- source_type: `SHIFT_REPORT_FOLLOWUP | TELEGRAM_TAG | EMAIL_FORWARD | FINANCE_ALERT | MEMORY_CREATE_ACTION | MANUAL_DRAFT | TREND_INSIGHT`
- source_refs[] (evidence pointers)
- title_draft, description_draft (optional)
- category_suggested (controlled taxonomy)
- workstream (Section 5)
- owner_suggested (optional)
- due_at_suggested (nullable; only if explicit)
- confidence per-field (0–1)
- evidence_quotes[] (must include the email instruction line for email-to-task)
- flags:
  - safety_risk (boolean)
  - finance_flag (boolean)
  - kitchen_equipment (boolean)
  - stock_type (enum; optional)
- status: `NEW | SNOOZED | TRIAGED_TO_TASK | DISMISSED | MERGED`
- snoozed_until (nullable)
- triage_owner_user_id

### 3.2 Task
Required fields:
- task_id, tenant_id, site_id, created_at
- created_from_candidate_id (nullable)
- title, description (optional)
- category (controlled taxonomy)
- workstream
- priority: `LOW | NORMAL | HIGH | URGENT` (default NORMAL)
- owner_user_id, requester_user_id (nullable)
- status: `OPEN | BLOCKED | DONE | CANCELLED`
- due_at (nullable)  
- next_check_in_at (**required if due_at null**)  
- attachments[] (refs)
- evidence_refs[] (required if created from external sources)
- last_activity_at

### 3.3 ChecklistItem
Required fields:
- checklist_item_id, task_id, text
- status: `OPEN | DONE`
- assigned_to_user_id (nullable) OR assigned_to_role (nullable)
- created_at, completed_at (nullable)

Rule: not independent tasks.

### 3.4 ReassignmentRequest
Required fields:
- request_id, task_id
- requested_by_user_id
- reason_text
- status: `OPEN | RESOLVED | REJECTED`
- routed_to_user_id (assignment authority)
- created_at, resolved_at (nullable)
- resolution_action: `KEEP_ASSIGNED | REASSIGN | CONVERT_TO_STEP | CANCEL_TASK` (nullable)

### 3.5 ClarificationRequest
Required fields:
- clarification_id
- linked_object_id (candidate_id or task_id)
- asked_to_user_id
- question_text
- status: `ASKED | ANSWERED | SNOOZED | ESCALATED | CLOSED`
- response_text (nullable)
- due_at (nullable)
- next_check_in_at (required if due_at null)

### 3.6 AttachmentRef
Required fields:
- attachment_id
- storage_uri (canonical object storage)
- source: `TELEGRAM | EMAIL | UPLOAD | OTHER`
- mime_type, filename, size_bytes, created_at
- source_pointer (telegram_file_id / email_attachment_id / etc.)

### 3.7 AuditEvent (append-only)
- object_type, object_id, event_type, actor_user_id, timestamp, payload

---

## 4) Intake feeds and what they become

### 4.1 Manual task creation (Manager)
- Manager uses “Create task” → **Task immediately**.
- Required inputs: site, title, owner, due date OR check-in.

### 4.2 Telegram bot-tagged message (high intent)
- Bot captures message + media as evidence.
- LLM drafts task card (bounded).
- Bot DMs the tagger: **Create / Edit / Cancel**.
- Only on Create does it become a Task.

Optional group acknowledgement:
- “✅ Captured — sent to @tagger to confirm.” (rate-limited)

### 4.3 Email-to-task (high intent)
Locked UX: **instruction is first line in forward**.
- Extract instruction line deterministically.
- LLM drafts task card (bounded).
- Bot DMs forwarder: **Create / Edit / Cancel / View attachments**.
- Only on Create does it become a Task.

If instruction missing:
- DM the forwarder to provide instruction (no guessing).

### 4.4 Shift report Follow-ups / Actions (Cadence Engine)
- Default: create **TaskCandidates** from Follow-ups bullets.
- Apply pipeline: normalise → de-dupe → safety classify → bundle → cap/overflow → route to triage (Section 9).

### 4.5 Finance alerts / clarifications (Virtual Controller)
- Create TaskCandidates (or ClarificationRequests) routed to triage (default GM).

### 4.6 Memory “Create action”
- High intent: DM confirm → Task
- Evidence refs include memory answer + cited docs.

### 4.7 Trend insights
- Always candidates (low confidence); surface in weekly triage digest.

---

## 5) Workstream/Area and flags

### 5.1 workstream values
`FOH | BOH | BAR | FINANCE | FACILITIES | MARKETING | ADMIN | UNKNOWN`

### 5.2 How workstream is set
1) User can pick in 1 tap during confirm/triage (optional but recommended).
2) Split shift reports set automatically (FOH section → FOH; BOH section → BOH).
3) Deterministic hints (e.g., Finance category).
4) LLM may suggest; triager can correct.

### 5.3 Flags
- **finance_flag**: keywords like credit, credit note, refund, invoice, dispute, claim.
- **stock_type**: `FOOD | BEVERAGE | NON_FOOD | UNKNOWN` (best effort).
- **kitchen_equipment**: walk-in, oven, fridge, extraction, dishwasher, etc.
- **safety_risk**: explicit hazard language (slippery, unsafe, injury, allergen, etc.).

---

## 6) Triage routing (defaults; configurable)

### 6.1 Roles in v0.1
- GM/AGM
- Head Chef / BOH lead
- BAR routes to GM in v0.1
- Optional: Ops Manager, Owner/Ops Director (fallback only)

### 6.2 Defaults (aligned to your answers)

#### Supplier / Delivery
- finance_flag=true → **GM triage**
- workstream=BAR → **GM triage**
- workstream=BOH → **Head Chef triage**
- else → **GM triage**

#### Procurement / Stock
- stock_type=NON_FOOD → **GM triage**
- stock_type=FOOD or workstream=BOH → **Head Chef triage**
- stock_type=BEVERAGE or workstream=BAR → **GM triage**
- else → **GM triage**

#### Staffing / People
- workstream=BOH → **Head Chef triage**
- else → **GM triage**

#### Maintenance / Facilities
- kitchen_equipment=true OR (category=Maintenance AND workstream=BOH) → **Head Chef triage**
- else → **GM triage**

#### Finance / Clarification
- default triage = **GM**

Fallback chain if role unmapped:
1) GM/AGM (site)
2) Ops Manager (tenant if configured)
3) Owner/Ops Director (tenant if configured)

---

## 7) Telegram UX flows

### 7.1 My To‑Do (DM)
Single combined list:
- Tasks I own
- Steps assigned to me

Must show:
- Site
- Due/check-in
- Step belonging to someone else’s task: “Step for {task} (Owner: {name})”
- Attachment indicator 📎

Pagination: 1–5 items/message; Prev/Next/Open/Filter by site.

### 7.2 Task detail (DM)
Buttons:
- Mark done
- Add update (text)
- Blocked / Unblocked
- Snooze
- View attachments
- Checklist
- Request reassignment
- Back

### 7.3 Candidate triage queue (DM)
Each candidate card shows:
- Title draft
- Category + workstream + key flags (safety/finance)
- Evidence quotes
- 📎 attachments

Buttons:
- Create task
- Edit fields
- Dismiss
- Snooze
- Ask clarification
- **Area override** (FOH/BOH/BAR/Finance/Facilities) — MUST

### 7.4 Create task flow (button-first)
- Pick/confirm owner
- Pick due date OR “no due date → set check-in”
- Optional checklist steps
- Confirm create

**Safety rule (MUST):**
- If candidate.safety_risk=true, “Create task” requires choosing a **due date** (no check-in-only).

### 7.5 Request reassignment (DM)
- Assignee taps “Request reassignment”
- Bot asks for reason (text)
- Routes to:
  1) task requester/creator if known else
  2) category triager (Section 6) else
  3) GM fallback

Triager actions:
- Keep assigned
- Reassign (person/role)
- Convert to checklist step under another owner
- Cancel task

**Reassignment SLA (MUST):**
- If reassignment request remains OPEN beyond configured SLA:
  - DM reminder to routed authority (rate-limited)
- Default: pause reminders to disputed assignee while request OPEN.

---

## 8) Due dates, check-ins, snooze, reminders

- If due_at null → next_check_in_at required.
- Snooze always sets resurfacing time.
- Reminders DM-only:
  - due-soon window (default 48h; config)
  - one acknowledgement prompt upon entering due-soon if no activity
  - any interaction counts as acknowledgement

---

## 9) Shift report candidate pipeline (MUST refinements)

Given a shift report Follow-ups/Actions section:

### 9.1 Normalise
- Split into bullets deterministically (line breaks/numbering).
- Preserve original bullet text as evidence.

### 9.2 De-dupe within report instance (MUST)
Before capping:
- Identify near-duplicate bullets within the same report instance.
- Merge into one candidate with multiple evidence quotes.

Config:
- dedupe_enabled (default true)
- dedupe_similarity_threshold (conservative default)
- dedupe_scope = within_report_instance

### 9.3 Safety classification (MUST)
- Detect safety_risk bullets deterministically (keywords + optional triager override).
- Safety candidates bypass cap.

Config:
- safety_bypass_enabled (default true)
- safety_requires_due_date_on_task (default true)
- safety_triage_escalation_hours (default e.g., 12; config)

### 9.4 Bundling into one candidate + checklist (MUST for v0.1)
If multiple bullets share a theme:
- create one bundled candidate with checklist suggestions.

Config:
- bundling_enabled (default true)
- bundling_trigger_min_bullets (default 3)

### 9.5 Cap + overflow (MUST)
After de-dupe/bundling:
- Create up to `max_per_instance` candidates (default 5)
- Safety bypass items created regardless
- Create one overflow candidate containing remaining bullets as evidence

Config:
- max_per_instance (default 5)
- overflow_enabled (default true)

### 9.6 Route to triage
- Use category/workstream/flags routing rules (Section 6).

---

## 10) Attachments and evidence

Automatic evidence attachments:
- Telegram tagged message + media
- Email forwarded attachments
- Shift report link and any report attachments

Storage:
- Canonical object storage partitioned by tenant/site.
- DB stores metadata and secure access handles.
- Telegram file ids preserved where helpful.

Telegram UI:
- 📎 indicator in list
- “View attachments” in detail

---

## 11) Metrics / prove it works
Minimum metrics:
- tasks created/completed by site/category/time
- time-to-triage, time-to-complete
- backlog and overdue count
- reassignment request rate + resolution time
- shift-report candidates created + overflow frequency

---

## 12) Config (canonical)
All knobs live under:
- `tenant_config.agents.action_hub`
- per-site override: `site_config.agents.action_hub`

Must include:
- triage routing (category/workstream/flags + fallbacks)
- candidate caps/overflow/bundling/dedupe
- safety escalation settings
- reassignment SLA settings
- due-soon window
- attachment limits

Use schema pointers:
- `docs/schemas/tenant_config.schema.latest.json`
- `docs/schemas/site_config.schema.latest.json`

---

## 13) Open items (defer)
- Cross-report duplicate detection (same issue across many days) — can be v0.2
- One-tap “create task from overflow bullet” — optional v0.1.3+
- Group acknowledgement auto-delete permissions nuances

---

*End of Action Hub Workflow Contract v0.1.2.*
