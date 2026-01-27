# Golden Scenarios — Action Hub (v0.1)

These golden scenarios are used as the cleanroom acceptance set for Action Hub v0.1.
They are referenced by:
- `prds/prd_action_hub_v0.1.json` (Test Plan)
- `docs/requirements_traceability.md` (REQ-AH-*)

Assume the standard Hospo-OS event envelope and canonical tables (`tasks`, `alerts`, `audit_log`, `agent_runs`) exist.

---

## GS-AH-01 — WhatsApp explicit task creates a Task with evidence + routing

**Setup**
- Tenant: `t_demo`
- Site: `s_camden`
- `tenant_config.agents.action_hub.capture.whatsapp.enabled = true`
- `tenant_config.agents.action_hub.capture.whatsapp.explicit_prefixes = ["task:"]`
- Bucket rule: keywords `["dust", "dirty", "clean"]` → bucket `cleanliness` → assigned role `GM`

**Input**
- Event: `whatsapp.message.received`
- Payload text: `task: Lampshades are dusty in booth 3. Please sort before service.`

**Expected**
- One row inserted into `tasks`:
  - `assigned_role = "GM"`
  - `status = "open"`
  - `approval_required = false`
  - `due_at` set using severity→due default
  - `evidence_bundle` includes `source_message_id` link + recommended_next_step
- One row inserted/updated in `ah_task_meta` linking `task_id` with:
  - `bucket = "cleanliness"`
  - `routing_reason_code = "bucket_keyword_match"`
- Audit log entries for capture + routing.
- No duplicate Task on webhook replay (idempotency by message id).

---

## GS-AH-02 — WhatsApp explicit task routes to Facilities and defaults due date

**Setup**
- Bucket rule: keywords `["broken", "leak", "lamp"]` → bucket `maintenance` → assigned role `Facilities Manager`

**Input**
- `task: The lamp above table 12 is broken (flickering).`

**Expected**
- Task assigned to `Facilities Manager`.
- Evidence bundle includes message id.
- Due date default matches config for bucket/severity.

---

## GS-AH-03 — Ambient WhatsApp actionable hint creates a Task Candidate only

**Setup**
- `tenant_config.agents.action_hub.capture.whatsapp.ambient_capture.mode = "candidates_only"`
- Trigger phrases include `"need to"`, `"please"`

**Input**
- Message text: `We need to deep clean the toilets again.` (no `task:` prefix)

**Expected**
- No Task created.
- One `ah_task_candidates` row created with `status = "new"`.
- Candidate includes suggested bucket + role based on keywords.
- Candidate can be accepted in triage to create a Task (creating the Task is part of GS-AH-04).

---

## GS-AH-04 — Candidate triage accept + merge-to-existing

**Setup**
- Existing Task: `T1` for `cleanliness` already open.
- New candidate created from GS-AH-03.

**Actions**
1) GM triages candidate and chooses **Merge to existing task T1**.
2) GM triages another candidate and chooses **Accept**.

**Expected**
- Merge:
  - Candidate status becomes `merged` and stores `merged_into_task_id = T1`.
  - Evidence link from candidate is appended to `T1` evidence bundle (or stored as an additional evidence link row in meta).
- Accept:
  - Candidate status becomes `accepted` and stores `created_task_id`.
  - New Task row exists with correct routing.

---

## GS-AH-05 — Due-date aware acknowledgement does NOT punish far deadlines

**Setup**
- Ack window hours = 48
- Due-soon window days = 7

**Input**
- Create Task `T_far` due in 14 days.

**Expected**
- `T_far` is **not** marked as ack-overdue.
- No escalation occurs.
- When `T_far` enters the due-soon window (<=7 days remaining), ack timers begin.

---

## GS-AH-06 — Weekly digest bundling + service-window gating

**Setup**
- Site service windows exist in `site_config.service_windows`.
- Weekly digest schedule is enabled.

**Expected**
- Digest sends a single bundled WhatsApp message per role per site, containing top N tasks.
- If the scheduled job runs during service, message is queued until service ends (unless P0).
- Audit log records digest payload (task ids) and delivery attempt.

---

## GS-AH-07 — Closure triggers continuous improvement follow-up + repeat detection

**Setup**
- Three cleanliness-related tasks exist within lookback window (e.g., 60–90 days).
- `repeat_detection.threshold_count = 3`.

**Actions**
- Mark third task as `resolved`.

**Expected**
- Action Hub flags repeat issue and creates a follow-up **candidate** (default mode) suggesting:
  - checklist/SOP update or root-cause review.
- Follow-up candidate includes references to the 3 related tasks in evidence links.

---

## GS-AH-08 — RBAC: management-only with role-scoped views

**Setup**
- Roles: Owner, GM, Head Chef.
- Tasks assigned to GM and Head Chef exist.

**Expected**
- GM can view all site tasks/candidates.
- Head Chef can view tasks assigned to Head Chef (and only those), plus evidence for those tasks.
- Owner can view all tasks/candidates across sites.
- No Staff role access in v0.1.


---

## Additions (2026-01-26) — Telegram-first v0.2 scenarios

### GS-AH-09 — Telegram group tag → DM confirmation → Task created
**Given** a site managers Telegram group chat is bound to `site_id=S1`  
**When** a manager posts “@HospoOSBot fridge leaking in prep, can someone sort tomorrow?” with a photo  
**Then**
- The raw update and photo are stored in GCS, and `ah_source_messages` is written (provider=telegram).
- A `ah_task_drafts` record is created and the tagger receives a DM Task Card preview with inline buttons.
- On **Confirm**, a Task is created in `tasks` and attachments are linked via evidence_bundle; assignee receives DM Task Card.

### GS-AH-10 — /mytasks pagination + updates
**Given** a user has > page_size open tasks  
**When** they DM `/mytasks`  
**Then** a single editable message is shown with pagination buttons.  
**When** the user presses “Complete” on a task  
**Then** the task transitions to resolved, audit_log is written, and the DM card updates idempotently.

### GS-AH-11 — Email-to-task (Option B) → DM confirmation
**Given** email capture is enabled and forwarding inbox is configured  
**When** an authorised user forwards an email with the first line “Please action: chase missing invoice credit”  
**Then** Action Hub creates a draft and sends a DM confirmation to the configured confirmer; attachments are preserved.

### GS-AH-12 — Shift report follow-ups → capped candidates + overflow
**Given** a shift report is submitted with 9 follow-up bullets  
**When** Action Hub processes it with max_candidates_per_shift_report=5  
**Then** 5 candidates are created and 1 overflow candidate summarises the remaining 4 (unless safety bypass applies).


## GS-AH-13 — Alerts Inbox triage (Open/Back/Assign)
- Given an agent alert (e.g., Virtual Controller) creates an Alert Inbox item in a manager's DM.
- When the manager opens Inbox, they see NEW vs READ (unhandled) items.
- When they Open an alert, they see details and can Create task, Snooze, Dismiss (if allowed), or Assign.
- When they press Back, they return to the list and the alert becomes READ but remains unhandled.
- When they Create task, the alert status becomes TASK_CREATED and links to the task.


## GS-AH-14 — “Where did it go?” undo + history
- Given a user completes a task from the Telegram task detail view.
- Then the task disappears from the active My To‑Do list.
- The bot sends a confirmation message with **Undo** and **View history (web)**.
- If user taps Undo within the configured window, task returns to Open and reappears in active list.
- If user taps View history, dashboard opens filtered to the task and shows full evidence.


## GS-AH-15 — P1 unread alert reminder
- Given a safety or urgent-margin alert is delivered into Inbox as NEW.
- If it remains NEW beyond `p1_unread_reminder_after_hours`, the system sends one reminder DM.
- Reminder includes a button to open Inbox and the alert.
- If opened, status becomes READ and no further reminders are sent.


## GS-AH-13B — Unified Inbox tabs (Review/Alerts)
- Given a manager has (a) one pending-confirm draft from a tagged message, (b) one shift-report follow-up candidate, (c) one reassignment request, and (d) one Virtual Controller alert.
- When they open **Inbox**, they can switch between **Review** and **Alerts** tabs.
- Review shows the draft/candidate/reassign items; Alerts shows the VC alert.
- Opening an item shows detail actions; **Back** returns to the list without forcing a handle action.
- /triage and /drafts open the Review tab filtered to the relevant items.
