# Action Hub — Alerts Inbox Contract (v0.1) Addendum (Telegram‑First)  
**Date:** 2026‑01‑27  
**Status:** Working addendum (approved interaction model)

This addendum defines the **Alerts Inbox** behaviour for Action Hub in Telegram, specifically to handle agent‑generated alerts (e.g. Virtual Controller) without spamming tasks or forcing immediate decisions.

---

## 1) Design principles (agreed)

- Alerts are **not tasks**.
- A manager should be able to **read** alerts without being forced to act immediately.
- Creating a task should only happen **after opening** the alert details.
- “Back” is required to support reading multiple alerts before deciding.
- All actions are **DM-first**; group messages only for minimal acknowledgements where relevant.

---

## 2) Object model

### 2.1 Alert (Inbox Item)
A first‑class object stored in the system of record (BigQuery/DB), with:
- `alert_id`
- `tenant_id`, `site_id` (nullable if tenant-wide)
- `source_agent` (virtual_controller, margin_guardian, cadence_engine, org_memory, etc.)
- `severity` (info / warning / urgent / safety)
- `title`
- `preview_lines[]` (1–2 short evidence lines)
- `data_updated_as_of` (timestamp)
- `evidence_refs[]` (links to evidence bundles, invoices, BQ rows, etc.)
- `status`:
  - `NEW` (never opened)
  - `READ` (opened but not handled)
  - `SNOOZED`
  - `ASSIGNED`
  - `DISMISSED`
  - `TASK_CREATED`
- `assigned_to_user_id` (current inbox owner)
- `snoozed_until` (nullable)
- `created_at`, `last_viewed_at`, `handled_at` (nullable)

---

## 3) Telegram UI

### 3.1 Persistent DM “Home panel”
Bot maintains a pinned DM message containing buttons (always present):
- **My To‑Do**
- **Inbox (Alerts)** (badge count: NEW+READ)
- **Create Task** (managers only)
- **Triage** (triagers only)
- **Help**

### 3.2 Inbox list view (editable message with pagination)
When user taps **Inbox (Alerts)**:
- Bot shows a paginated list (1–5 alerts per page), in a single editable message.

Each alert row shows:
- title
- severity badge
- `data_updated_as_of`
- status marker: NEW or READ (if unhandled)
- 📎 indicator if attachments exist (optional)

Buttons:
- Prev / Next
- **Open** (opens selected alert)
- Filter (optional; site/agent)

### 3.3 Alert detail view (“Open”)
Pressing **Open** edits the same message into **detail mode**, showing:
- title
- preview + key evidence snippet(s)
- data updated as of
- links to evidence (button: View evidence)

Buttons (detail mode):
- **Create task** (only after Open)
- **Snooze**
- **Dismiss** (if allowed for this alert type)
- **Assign** (short label, approved)
- **Back** (returns to inbox list without handling)

### 3.4 Back button semantics (approved)
- **Back** returns to the **Inbox list view**, without changing the alert state beyond:
  - setting status from NEW → READ (if it was NEW)
  - updating `last_viewed_at`
- Back does **not** snooze, dismiss, assign or create tasks.
- This supports “read multiple alerts before deciding what to do”.

---

## 4) Action semantics

### 4.1 Create task
- Allowed only from the **detail view** (after Open).
- Opens normal Action Hub task creation:
  - uses alert evidence and suggested next steps
  - runs LLM structuring bounded to alert content (title/description/category/owner suggestion)
  - requires confirm tap (consistent with high intent flows) OR creates task directly because user explicitly pressed Create task (implementation choice; recommended: create task directly with an edit step)
- When task is created:
  - alert status becomes `TASK_CREATED`
  - task stores back-reference to `alert_id`
  - inbox badge count decreases accordingly

### 4.2 Snooze
- Snooze sets `snoozed_until`.
- Alert status becomes `SNOOZED`.
- Snoozed alerts are hidden from the default NEW/READ list until resurfaced.
- On resurfacing time, status returns to READ (unhandled) and appears at top.

### 4.3 Dismiss
- Allowed only for alerts flagged as dismissible.
- Requires a reason selection (buttons):
  - Not relevant
  - Duplicate
  - Already handled
  - False positive
- Status becomes `DISMISSED`.
- Safety/compliance alerts are not dismissible by default (configurable).

### 4.4 Assign
- Assign moves the alert to another user’s Inbox (reassign `assigned_to_user_id`).
- Requires selecting a target user (or role → resolves to user).
- Optional: reason note (short text).
- Status becomes `ASSIGNED` for sender; for recipient it appears as `NEW`.
- This is used when the sender wants someone else to decide whether it should become a task.

---

## 5) Notification behaviour (spam control)

- Alerts create **one DM notification** to the current inbox owner at creation time (subject to quiet hours policy).
- If many alerts arrive in a short window, bot can send a bundled notification:
  - “You have 6 new alerts” with a button opening Inbox.
- Quiet hours policy applies by default; safety alerts may bypass (config).

---

## 6) Config knobs (canonical)

All settings live under:
- `tenant_config.agents.action_hub.alerts_inbox`
- optional per-site override: `site_config.agents.action_hub.alerts_inbox`

Minimum knobs:
- `enabled`
- `quiet_hours_behavior` (queue/digest)
- `allow_dismiss_by_severity` (e.g. dismiss allowed for info/warning only)
- `assign_enabled`
- `max_alerts_in_burst_before_bundle` (default 5)
- `bundle_window_seconds` (default 120)
- `badge_counts_include_read_unhandled` (default true)

---

## 7) Acceptance criteria (v0.1)
- User can open multiple alerts and go Back without being forced to act.
- Inbox shows NEW vs READ (unhandled) clearly.
- Create task is only available after Open.
- Assign moves alert to another user and it shows as NEW for recipient.
- Alert→Task linkage is recorded and drillable from dashboard.

---

*End of addendum.*
