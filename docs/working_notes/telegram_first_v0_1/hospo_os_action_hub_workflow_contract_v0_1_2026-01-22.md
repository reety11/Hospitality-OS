# Action Hub Workflow Contract (v0.1) — Telegram-First (2026-01-22)

This document defines the **end-to-end workflow contract** for the Hospo‑OS Action Hub in v0.1, in a way that a coding agent can implement without guessing.

It is designed for:
- **Telegram as the primary interaction UI** (DM-first; groups for visibility where needed).
- **Deterministic-first** operations; LLM used only for drafting/structuring under strict rules.
- **Humans in the loop**: candidates → triage → tasks (unless a user explicitly creates a task with complete fields).
- **Update-never-overwrite**: audit trail and versioning.

This contract focuses on workflows and system behaviour (not code).

---

## 1) Purpose (plain English)

Action Hub is the **work system of record** for Hospo‑OS:
- captures follow-ups/actions from shift reports, finance clarifications, chat messages, and memory chat
- turns them into **owned work** with deadlines and accountability
- makes sure work does **not get lost** (snooze/resurface, blocked, escalation)

Telegram is the primary UI so site teams can:
- see “My To‑Do”
- claim/complete tasks
- add updates and photos
- respond to clarifications
…without needing a desktop workflow.

---

## 2) Non-goals for v0.1 (explicit exclusions)

Action Hub v0.1 is **not**:
- a full project management tool (dependencies, Gantt, time tracking)
- a full-featured external ticketing system replacement
- a “chat history” store (all work must become objects in the database)

Web UI in v0.1 is minimal and exists as a **control plane** (filters, audit, bulk triage), not the primary workflow surface.

---

## 3) Core objects (what must exist in storage)

### 3.1 TaskCandidate
A proposed piece of work not yet confirmed.

Required fields:
- candidate_id
- tenant_id
- site_id (required; “Unknown” not allowed for persisted candidates)
- created_at
- source_type: {shift_report_followups, telegram_message, finance_alert, memory_chat, manual}
- source_refs[] (links to evidence: message_id, report_id, invoice_id, etc.)
- title_draft
- description_draft (may be empty)
- category_suggested (from controlled taxonomy)
- assignee_suggested (role or person, optional)
- due_at_suggested (only if explicit in evidence; otherwise null)
- confidence: {title, category, due_at, assignee} (0–1)
- evidence_quotes[] (short snippets pointing to the source)
- status: {new, snoozed, triaged_to_task, dismissed, merged}
- snoozed_until (if snoozed)
- triage_owner_user_id (who is responsible for deciding)

### 3.2 Task
A confirmed work item.

Required fields:
- task_id
- tenant_id
- site_id
- created_at
- created_from_candidate_id (optional)
- title (final)
- description (final)
- category (controlled taxonomy)
- priority: {low, normal, high, urgent} (optional; default normal)
- owner_user_id (the person accountable end-to-end)
- requester_user_id (optional)
- due_at (optional but strongly encouraged)
- status: {open, blocked, done, cancelled}
- next_check_in_at (required when due_at is null; prevents “no due date” from being lost)
- checklist_items[] (optional)
- attachments[] (optional)
- evidence_refs[] (required if created from another agent; otherwise optional)
- last_activity_at

### 3.3 ChecklistItem (lightweight subtasks)
A step inside a task.

Required fields:
- checklist_item_id
- task_id
- text
- status: {open, done}
- assigned_to_user_id (optional) OR assigned_to_role (optional)
- created_at
- completed_at (if done)

**Key v0.1 rule:** checklist items are not independent tasks (no separate due dates/escalations).

### 3.4 ClarificationRequest (special “work request”)
Used when a task/candidate needs info (e.g., “which supplier is this?”).

Required fields:
- clarification_id
- linked_object: {candidate_id|task_id|finance_alert_id}
- asked_to_user_id
- question_text
- response_text (nullable)
- status: {asked, answered, snoozed, escalated, closed}
- due_at (optional)
- next_check_in_at (required if due_at null)

### 3.5 Audit Event (append-only)
Every meaningful change emits an event (append-only):
- created, triaged, assigned, due_date_changed, snoozed, blocked, unblocked, checklist_changed, completed, reopened, cancelled, etc.

---

## 4) Controlled taxonomy (categories) — v0.1 minimum

Categories must come from a controlled list (tenant-configurable later), e.g.:
- Maintenance / Facilities
- Supplier / Delivery
- Staffing / People
- Guest / Service incident
- Procurement / Stock
- Finance / Clarification
- Compliance / Safety
- Marketing / Content
- Admin / Misc

**Rule:** category selection and routing are deterministic. LLM may only suggest.

---

## 5) State machines

### 5.1 Candidate state machine
- new
- snoozed (with snoozed_until)
- triaged_to_task
- dismissed
- merged (into another candidate or task)

### 5.2 Task state machine
- open
- blocked (must have blocked_reason and/or blocker_note)
- done (must have completion_note optional)
- cancelled (optional reason)

### 5.3 Checklist item state machine
- open ↔ done

---

## 6) Telegram surfaces and workflows

### 6.1 “My To‑Do” (DM) — canonical inbox
Each user has one DM thread with the bot.

**My To‑Do includes:**
1) **Tasks I own** (Task.owner_user_id = me)
2) **Steps assigned to me** (ChecklistItem.assigned_to_user_id = me OR role resolved to me)

Sorting order:
- overdue items (tasks + steps)
- due soon items (tasks + steps)
- everything else

Each item is labelled with:
- site
- due date (or “check-in date”)
- status indicator (open/blocked)

Pagination:
- show 1–5 items per message
- buttons: Prev / Next / Open / Filter by site

### 6.2 Task detail view (DM)
When user opens an item, show a detail card with:
- title, site, due, status, owner
- evidence link(s)
- checklist summary (e.g., 2/5 done)

Buttons:
- Mark done
- Add update
- Blocked / Unblocked
- Snooze
- Reassign (if permitted)
- Checklist (view/edit)
- Add photo
- Back to list

### 6.3 Checklist interaction (DM)
Checklist view shows each item with:
- tick button (mark done)
- “assign” button (optional)
- “add item” button

Assignment options:
- Assign to person (from site user list)
- Assign to role (Finance/Ops/Facilities/etc.)

When assigned:
- assignee receives DM: “Step assigned: {text} (Task {id})” with buttons:
  - Mark step done
  - Add note
  - Open task

### 6.4 Candidate triage queue (DM for triagers)
Triagers (e.g., site GM/AGM or provider) have a “Triage” view:
- shows candidate summary + evidence quote(s)
Buttons:
- Create task
- Dismiss
- Snooze
- Ask clarification
- Merge (optional v0.1)

**Create task** flow (button-driven):
- Confirm site (if needed)
- Pick owner (person or role -> resolves to person)
- Pick due date (quick options) OR “No due date (set check-in)”
- Optional: add checklist items (suggested)

### 6.5 Creating a task directly (DM)
If a user intentionally creates work (“Create task”):
- system can create a Task immediately if required fields are provided:
  - site, title, owner, due/check-in
- otherwise create a TaskCandidate for triage.

---

## 7) Due dates, check-ins, snoozing (don’t let work get lost)

### 7.1 Due date vs check-in
- If a task has a due date: due_at is set.
- If a task has no due date: next_check_in_at is required (e.g., “check in next Tuesday”).

### 7.2 Snooze behaviour
Snooze always sets a next time the item resurfaces:
- snooze options: later today / tomorrow / 3 days / 1 week / custom
- snoozed items return to My To‑Do at snoozed_until
- repeated snoozes can trigger escalation (configurable later)

### 7.3 “Due soon” and acknowledgement principle (from prior decisions)
- Acknowledgement should be **due-date-aware** and “silent” until the task becomes due soon.
- Default interpretation for v0.1:
  - “Due soon” window is configurable (often 48h).
  - When an item enters due-soon and has no activity/ack, bot sends a single DM prompt:
    “Due soon — acknowledged?” Buttons: Got it / Snooze / Blocked
  - Any interaction (open, update, snooze, block) counts as acknowledgement.

---

## 8) LLM involvement (strict rules)

LLM is used only where it reduces operator workload **without inventing facts**:

### 8.1 When LLM can run
- Converting unstructured follow-ups text into candidate drafts (ShiftReport Follow-ups/Actions section)
- Interpreting Telegram “action-like” messages into candidate drafts (if enabled)
- Producing short summaries for triage cards (optional)

### 8.2 What LLM must never do
- Invent a due date. Due date may only be suggested if **explicitly stated** in evidence (“tomorrow”, “by Friday”, etc.).
- Invent an assignee. It may suggest based on category routing rules, but routing is deterministic.
- Create tasks automatically without human confirmation (unless user explicitly creates a task with complete fields).

### 8.3 Evidence requirement
Every candidate created by LLM must carry:
- evidence quote(s)
- source reference link(s)
- confidence scores

---

## 9) Notifications and digests

### 9.1 Immediate notifications
- When a task is assigned to a user: send a DM “New task assigned” with Open/Snooze.
- When a checklist item is assigned: send DM “Step assigned”.

### 9.2 Digest (optional in v0.1)
Daily digest to leadership could include:
- overdue tasks by site
- blocked tasks needing escalation
- untriaged candidates count

---

## 10) Failure handling and safety

- If the bot cannot DM a user (they have not started the bot), the system must:
  - mark assignment as “delivery failed”
  - notify the assigner/triager
  - suggest reassigning or onboarding that user

- Dedupe:
  - candidates from the same source should have idempotency keys (e.g., report_id + bullet_hash)

- Concurrency:
  - first-write-wins for state changes, with conflict events recorded

---

## 11) Open items to lock after first critique
- Exact “triage owner” mapping (who triages which categories/sites).
- Whether “merge candidates” is needed in v0.1 (can be postponed).
- Default check-in interval for tasks with no due dates.
- Which roles are allowed to reassign or cancel tasks (RBAC matrix).

---

*End of contract.*
