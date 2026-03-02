# Hospo-OS Operational API Contract (Action Hub + Shift Reports) — v0.1

Date: 2026-03-02

Purpose:
- Define the **canonical API contract** that Hospo-dash (web review surface) uses to read/write operational state.
- Ensure Telegram + dashboard are consistent views over the same Hospo-OS domain state.

Binding constraints (from decision lock):
- Hospo-OS owns operational state (Postgres source of truth).
- Hospo-dash must not duplicate operational state; it must consume these APIs.

---

## 0) Conventions

### 0.1 Auth (service-to-service)

All endpoints in this contract require:

- `Authorization: Bearer <token>` where `<token>` equals env `HOSPO_API_TOKEN` in Hospo-OS.

If the header is missing/invalid:
- return `403`.

### 0.2 Actor headers (audit)

All mutating endpoints must include:

- `x-hospo-actor-id: <string>`

This value is written into the Hospo-OS audit log as `actor_id`.

If omitted, Hospo-OS will record actor as `"api"`.

### 0.3 Multi-tenancy parameters

All endpoints require query params:

- `tenant_id` (string)
- `site_id` (string) unless the endpoint is explicitly cross-site

---

## 1) Domain enums (canonical)

### 1.1 Task

`Task.status` (operational, shared semantics with Telegram `/todo`):

- `open`
- `in_progress`
- `blocked`
- `completed`

Unknown values must be rejected at the API boundary (`400`).

### 1.2 Inbox items

Inbox is a view over multiple backing entities.

- `InboxItem.kind`:
  - `draft` (TaskDraft)
  - `triage` (Candidate)
  - `reassign` (Task with reassign request)
  - `alert` (Alert)

`TaskDraft.status`:
- `pending_confirm`
- `confirmed`
- `cancelled`
- `expired`

`Candidate.status`:
- `pending` / `pending_triage`
- `accepted`
- `dismissed`
- `merged`

`Alert.status`:
- `NEW`
- `READ`
- `SNOOZED`
- `ASSIGNED`
- `DISMISSED`
- `TASK_CREATED`

### 1.3 Shift reports

`ShiftReport.status`:
- `claimed`
- `in_progress`
- `submitted_final`
- `submitted_partial`

`ShiftReportSection.status`:
- `open`
- `claimed`
- `in_progress`
- `submitted`
- `missing`

---

## 2) Schemas

### 2.1 Task (response shape)

```json
{
  "tenant_id": "t-001",
  "task_id": "uuid",
  "site_id": "site-001",
  "title": "Fix fridge leak",
  "summary": "Call engineer tomorrow AM",
  "severity": "P2",
  "status": "open",
  "assigned_role": "manager",
  "assigned_to_provider_user_id": "<telegram_user_id>",
  "created_at": "2026-03-02T18:00:00Z",
  "due_date": "2026-03-03",
  "due_time_local": "09:00",
  "source_type": "telegram",
  "source_record_id": "<provider_message_id>",
  "source_draft_id": "<draft_id>|null",
  "metadata": {
    "confidence": 0.92,
    "reason_codes": ["extracted_from_operator_text"],
    "evidence_links": ["gs://..."],
    "evidence_bundle": {"...": "..."}
  }
}
```

Notes:
- `metadata` is the extension surface; clients must tolerate additional keys.

### 2.2 InboxItem (response shape)

```json
{
  "kind": "draft",
  "item_id": "draft_id",
  "label": "Task draft: Fix fridge leak",
  "created_at": "2026-03-02T18:00:00Z",
  "site_id": "site-001",
  "status": "pending_confirm",
  "summary": "...",
  "linked_task_id": null,
  "confidence_score": 0.82,
  "reason_codes": ["needs_confirmation"]
}
```

Notes:
- `status` meaning depends on `kind`.

### 2.3 ShiftReportSummary (list)

```json
{
  "tenant_id": "t-001",
  "shift_report_id": "site-001|2026-03-02|dinner",
  "site_id": "site-001",
  "service_date": "2026-03-02",
  "service_name": "dinner",
  "status": "submitted_final",
  "created_at": "2026-03-02T16:00:00Z",
  "submitted_at": "2026-03-02T18:10:00Z"
}
```

### 2.4 ShiftReportDetail

```json
{
  "report": { "...": "..." },
  "sections": [
    {
      "section_id": "foh",
      "section_type": "foh",
      "status": "submitted",
      "claimed_by_user_id": "hospo-user-uuid",
      "module_answers_json": {"...": "..."},
      "followups_text": "...",
      "audio_refs_json": {"...": "..."}
    }
  ],
  "transcription": {
    "status": "completed|pending|failed|unavailable",
    "last_updated_at": "2026-03-02T18:05:00Z",
    "metadata": {"...": "..."}
  }
}
```

---

## 3) Endpoints

### 3.1 Action Hub — To-Do list

`GET /api/v1/action-hub/todo?tenant_id=...&site_id=...`

Response:

```json
{ "items": [<Task>], "as_of": "2026-03-02T18:00:00Z" }
```

### 3.2 Action Hub — Inbox (Review + Alerts)

`GET /api/v1/action-hub/inbox?tenant_id=...&site_id=...&tab=review|alerts`

Response:

```json
{ "items": [<InboxItem>], "as_of": "2026-03-02T18:00:00Z" }
```

### 3.3 Task actions

All task action endpoints must:
- be idempotent on `(tenant_id, task_id, action, actor_id, idempotency_key)`
- write an audit log entry including before/after state

#### Complete

`POST /api/v1/action-hub/tasks/{task_id}/complete?tenant_id=...&site_id=...`

#### Snooze

`POST /api/v1/action-hub/tasks/{task_id}/snooze?tenant_id=...&site_id=...`

Body:

```json
{ "snoozed_until": "2026-03-03T09:00:00Z" }
```

#### Reassign

`POST /api/v1/action-hub/tasks/{task_id}/reassign?tenant_id=...&site_id=...`

Body:

```json
{ "assigned_role": "kitchen", "assigned_to_provider_user_id": null, "reason": "..." }
```

---

## 4) Versioning

- This file is immutable once shipped.
- New versions must be added as new files (e.g. `..._v0.2.md`).
- `docs/contracts/hospo_os_operational_api.latest.md` must point to the newest version.
