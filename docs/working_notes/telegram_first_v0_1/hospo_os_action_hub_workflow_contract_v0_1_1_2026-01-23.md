# Hospo‑OS — Action Hub Workflow Contract (v0.1.1) — Telegram‑First  
**Date:** 2026‑01‑23  
**Status:** Working contract (aligned to current decisions)  
**Supersedes:** Action Hub workflow contract v0.1 (draft)

This document is the **implementation-grade workflow contract** for Action Hub in v0.1.1, written in plain English but precise enough to build.

It incorporates the following companion decisions/addenda (append-only):
- **Email-to-task intake addendum (v0.1)** — first-line instruction + DM confirm.
- **Triage routing refinements (v0.1.1 + v0.1.2)** — workstream/area, BOH staffing/maintenance, supplier finance disputes, etc.
- **Candidate caps & overflow addendum (v0.1)** — max 5 per shift report instance + safety bypass + overflow.

---

## 0) What Action Hub is (in one sentence)
Action Hub is the **system of record for operational work**: it captures actions from Telegram, Cadence, Finance and Memory, routes them to the right internal triagers, and turns them into **owned tasks** with reminders so nothing gets lost.

---

## 1) Non‑negotiable principles

### 1.1 Telegram-first UX
- Telegram **DM** is the primary UI for individuals (inbox, triage, tasks).
- Telegram **groups** are used sparingly (visibility, “captured” acknowledgements), **not** as the main task UI.

### 1.2 Human-in-the-loop
- Most incoming items start as **TaskCandidates** and require triage to become a Task.
- Exceptions exist for explicit, high-intent flows (see “Direct Task Creation”).

### 1.3 Deterministic-first
- Routing and calculations are deterministic.
- LLM can draft summaries/fields, but **must not invent**.

### 1.4 Provider does not triage BAU
- After onboarding, provider is not a triage operator.
- Client roles (GM/Head Chef) own triage.

### 1.5 Update-never-overwrite
- All meaningful changes emit **append-only audit events**.
- Objects can be versioned (recommended for any “edit after submit” scenario).

---

## 2) Key v0.1.1 decisions (locked)

1) **Managers-only can create tasks directly** in v0.1.
2) **Bot-tagged messages** and **email-to-task** require a **1-tap confirm** by the initiating manager before a task is created.
3) **No “assignee acceptance”** step. Instead: due-soon acknowledgement and “request reassignment”.
4) **Task updates are text-only** in v0.1 (voice remains for shift reports only).
5) **DM-only notifications** for tasks (no group task spam).
6) **Attachments are supported** during task creation and updates; source messages/emails become evidence attachments automatically.
7) **Candidate cap from shift reports:** default **max 5 candidates per shift report instance**, with **safety bypass** and **overflow candidate**.

All thresholds/limits must live in config (see Section 12).

---

## 3) Core objects (storage contracts)

### 3.1 TaskCandidate
A proposed work item not yet confirmed.

**Required fields**
- candidate_id
- tenant_id
- site_id
- created_at
- source_type:  
  `SHIFT_REPORT_FOLLOWUP | TELEGRAM_TAG | EMAIL_FORWARD | FINANCE_ALERT | MEMORY_CREATE_ACTION | MANUAL_DRAFT | TREND_INSIGHT`
- source_refs[] (evidence pointers: telegram_message_id, shift_report_id, email_message_id, invoice_id, etc.)
- title_draft
- description_draft (optional)
- category_suggested (controlled taxonomy)
- workstream (see Section 5)
- owner_suggested (person or role, optional)
- due_at_suggested (nullable; only if explicit)
- confidence: object with per-field scores (0–1)
- evidence_quotes[] (must include the “instruction line” for email-to-task)
- status: `NEW | SNOOZED | TRIAGED_TO_TASK | DISMISSED | MERGED`
- snoozed_until (nullable)
- triage_owner_user_id (who must triage it)

### 3.2 Task
A confirmed work item.

**Required fields**
- task_id
- tenant_id
- site_id
- created_at
- created_from_candidate_id (nullable)
- title
- description (optional)
- category (controlled taxonomy)
- workstream
- priority: `LOW | NORMAL | HIGH | URGENT` (default NORMAL)
- owner_user_id (accountable end-to-end)
- requester_user_id (nullable)
- status: `OPEN | BLOCKED | DONE | CANCELLED`
- due_at (nullable)
- next_check_in_at (required if due_at is null)
- attachments[] (refs)
- evidence_refs[] (refs; required if created from external sources like email/shift report/finance alert)
- last_activity_at

### 3.3 ChecklistItem (lightweight step)
**Required fields**
- checklist_item_id
- task_id
- text
- status: `OPEN | DONE`
- assigned_to_user_id (nullable)
- assigned_to_role (nullable)
- created_at
- completed_at (nullable)

**v0.1 rule:** checklist items are not independent tasks (no separate due dates).

### 3.4 ReassignmentRequest
**Required fields**
- request_id
- task_id
- requested_by_user_id
- reason_text
- status: `OPEN | RESOLVED | REJECTED`
- routed_to_user_id (triage authority)
- created_at
- resolved_at (nullable)
- resolution_action: `KEEP_ASSIGNED | REASSIGN | CONVERT_TO_STEP | CANCEL_TASK` (nullable)

### 3.5 ClarificationRequest
Used when the triager needs extra info.

**Required fields**
- clarification_id
- linked_object_id (candidate_id or task_id)
- asked_to_user_id
- question_text
- status: `ASKED | ANSWERED | SNOOZED | ESCALATED | CLOSED`
- response_text (nullable)
- due_at (nullable)
- next_check_in_at (required if due_at null)

### 3.6 AttachmentRef
A canonical attachment reference (used by tasks, candidates, and evidence).

**Required fields**
- attachment_id
- storage_uri (canonical object storage)
- source: `TELEGRAM | EMAIL | UPLOAD | OTHER`
- mime_type
- filename
- size_bytes
- created_at
- source_pointer (e.g., telegram_file_id or email_attachment_id)

### 3.7 AuditEvent (append-only)
Every important change emits an event:
- object_type, object_id
- event_type (created, triaged, assigned, snoozed, blocked, unblocked, updated, completed, reassignment_requested, reassigned, etc.)
- actor_user_id
- timestamp
- payload (diff/metadata)

---

## 4) Intake feeds and what they become (plain English)

### 4.1 Manual task creation (Manager)
- If a **manager** uses “Create task” intentionally:
  - it becomes a **Task immediately** (no candidate queue)
  - required inputs: site, title, owner, due date or check-in

### 4.2 Telegram bot-tagged message (high intent)
**In a group or DM**
1) Bot captures the message as evidence (and any attached media).
2) Bot runs LLM to draft task fields (bounded).
3) Bot sends the **tagger a DM** with a draft task card:
   - Create task / Edit / Cancel
4) Only when tagger taps **Create task** does it become a Task.

**Optional group acknowledgement**
- If bot is tagged in a group, it may post:
  - “✅ Captured — sent to @tagger to confirm.”
- This should be rate-limited.

### 4.3 Email-to-task (high intent)
**User preference (locked): instruction = first line in the forward**
1) Manager forwards email to capture inbox and writes instruction line at top.
2) System extracts instruction line deterministically.
3) LLM drafts task card (bounded context).
4) Bot DMs the forwarder a task card:
   - Create task / Edit / Cancel / View attachments
5) On Create, Task is created; attachments become evidence refs.

If instruction line missing:
- bot DMs the forwarder to supply an instruction (no guessing).

### 4.4 Shift report Follow-ups / Actions (Cadence Engine)
- Follow-ups bullets become **TaskCandidates** by default.
- Candidate creation uses caps/overflow rules (Section 9).
- Candidates route to triage based on category + workstream + flags (Section 6).

### 4.5 Finance alerts / clarifications (Virtual Controller)
- Finance alerts create **TaskCandidates** (or ClarificationRequests) routed to the configured triage authority (default GM).
- Provider is not the triager post-onboarding.

### 4.6 Memory “Create action”
- When a manager presses “Create action” from memory chat:
  - treat as high intent → DM draft card → manager confirms → Task
  - evidence refs include the memory answer + cited SOP/doc snippets.

### 4.7 Trend insights (weekly/monthly)
- Trend outputs are **always candidates** (low confidence).
- Surface in a weekly triage digest, not as urgent tasks.

---

## 5) Workstream/Area and flags (routing realism)

### 5.1 workstream values (v0.1)
`FOH | BOH | BAR | FINANCE | FACILITIES | MARKETING | ADMIN | UNKNOWN`

### 5.2 How workstream is set (low friction)
1) User can choose it in 1 tap during confirm/triage (optional).
2) Split shift reports set it automatically:
   - FOH section → FOH
   - BOH section → BOH
3) Deterministic hints (e.g., category Finance → FINANCE)
4) LLM may suggest with confidence; triager can correct.

### 5.3 finance_flag (supplier disputes)
`finance_flag=true` if evidence includes words like:
- credit, credit note, refund, invoice, billing, overcharged, claim, dispute

### 5.4 stock_type (procurement)
`FOOD | BEVERAGE | NON_FOOD | UNKNOWN` (best effort)  
- derived from supplier mapping where possible, else simple keywords, else LLM suggestion.

### 5.5 kitchen_equipment flag (maintenance)
If the maintenance issue relates to kitchen equipment (walk-in, oven, fridge, extraction, etc.) set `kitchen_equipment=true`.

---

## 6) Triage routing rules (aligned to your answers)

### 6.1 Roles in v0.1
- GM/AGM
- Head Chef / BOH lead
- (BAR routes to GM for v0.1)
- optional: Ops Manager, Owner/Ops Director (fallback only)

### 6.2 Category + workstream routing (defaults)
These are **defaults** and must be editable in config (Section 12).

#### Supplier / Delivery
- If finance_flag=true → **GM triage**
- Else if workstream=BAR → **GM triage**
- Else if workstream=BOH → **Head Chef triage**
- Else → **GM triage**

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

#### Guest incidents / FOH service / Admin
- default triage = **GM**

#### Finance / Clarification
- default triage = **GM** (even if a finance contact exists; configurable later)

### 6.3 Fallback chain
If the resolved triager role has no mapped user:
1) GM/AGM (site)
2) Ops Manager (tenant, if configured)
3) Owner/Ops Director (tenant, if configured)

---

## 7) Telegram UX flows (what users actually do)

### 7.1 My To‑Do (DM)
Single combined list showing:
- Tasks I own
- Steps assigned to me (checklist items)

**Must include labels**
- Site
- Due date or check-in
- If a step belongs to another owner’s task: show “Step for: {task title} (Owner: {name})”
- Attachment indicator 📎 where applicable

**Pagination**
- 1–5 items per message
- Prev / Next / Open / Filter (by site)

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

### 7.3 Candidate triage queue (DM for triagers)
Each card shows:
- evidence quote(s) (shift report bullet, instruction line, etc.)
- suggested category/workstream/owner
- attachment indicator

Buttons:
- Create task
- Edit fields
- Dismiss
- Snooze
- Ask clarification
- (Optional) Merge duplicate (can be v0.2)

**Create task flow (button-first)**
- Choose owner (person or role)
- Choose due date (quick options) OR “No due date → set check-in”
- Optional checklist items
- Confirm create

### 7.4 Request reassignment (DM)
- Assignee taps “Request reassignment”
- Bot asks for a reason (text)
- Request routes to:
  1) task requester/creator (if known), else
  2) category triager (Section 6), else
  3) GM fallback

Triager receives card with actions:
- Keep assigned
- Reassign
- Convert to checklist step under another owner
- Cancel task

---

## 8) Due dates, check-ins, snooze, reminders (don’t lose work)

### 8.1 Due date vs check-in (locked)
- If due_at is null, next_check_in_at is required.

### 8.2 Snooze
- Snooze always sets a resurfacing time.
- Snooze options: later today / tomorrow / 3 days / 1 week / custom.

### 8.3 Reminders (DM-only)
- No constant nagging.
- Reminder logic is due-date-aware:
  - “Due soon” window defaults to 48h (config).
  - entering due-soon triggers a single “acknowledge” prompt if no activity.
- Any interaction counts as acknowledgement (open, snooze, update, block, etc.).

---

## 9) Candidate caps, overflow and bundling (shift reports)

### 9.1 Default cap
- max 5 candidates per shift report instance (site × service × date)

### 9.2 Safety bypass
- safety/compliance follow-ups bypass the cap.

### 9.3 Overflow candidate
- if more than cap, create:
  - top N candidates (N=cap)
  - one “Overflow candidate” containing remaining bullets as evidence

### 9.4 Deterministic “top N” selection
- score bullets using deterministic urgency/severity keywords
- tie-break with category severity ordering:
  safety > maintenance > supplier > stock > staffing > guest > admin

### 9.5 Bundling
- if many bullets share a theme, prefer one candidate with a checklist draft.

All of the above must be configurable in tenant/site config.

---

## 10) Attachments and evidence (important)

### 10.1 What becomes an attachment automatically
- Telegram tagged message: the message and media become evidence attachments.
- Email-to-task: email attachments become evidence attachments.
- Shift report: link to report + any report attachments become evidence refs.

### 10.2 Storage
- Attachments stored in canonical object storage partitioned by tenant/site.
- DB stores attachment metadata + signed-link policy as appropriate.
- Telegram file ids preserved where useful for retrieval.

### 10.3 In Telegram UI
- Task list shows 📎 if attachments exist.
- Task detail includes “View attachments”.

---

## 11) Metrics / “prove it works” (dashboard inputs)

Minimum metrics to support a simple mobile-first dashboard:
- tasks created per day/week by site/category
- tasks completed per day/week by site/category
- median time-to-complete (and p90)
- backlog size and overdue count
- triage backlog size, time-to-triage
- reassignment request rate

---

## 12) Config plan (canonical)

All thresholds and routing knobs must live under:
- `tenant_config.agents.action_hub`
- optional overrides: `site_config.agents.action_hub`

Key knobs (minimum):
- triage routing table (category/workstream/flags + fallbacks)
- due-soon window
- candidate caps + overflow + bundling
- attachment limits (max size, allowed types)
- role mappings (GM, Head Chef, etc.)

Use schema pointers (do not hardcode versions):
- `docs/schemas/tenant_config.schema.latest.json`
- `docs/schemas/site_config.schema.latest.json`

---

## 13) Open items (to decide later)
- Whether “merge duplicates” must be in v0.1 or can wait.
- Whether to auto-delete group acknowledgements for bot-tag captures.
- Whether to pause reminders while reassignment request is open (recommended yes).

---

*End of Action Hub Workflow Contract v0.1.1.*
