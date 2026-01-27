# Hospo‑OS v0.1 — “Prove It Works” Dashboard & Reporting Spec (Action Hub + Cadence)  
**Date:** 2026‑01‑23  
**Scope:** v0.1 (mobile‑first web control plane; Telegram remains primary UI)

This spec defines the minimum dashboards/reports needed to:
1) prove Hospo‑OS is creating and completing tasks faster than before
2) identify operational bottlenecks (triage backlog, reassignment loops, overdue work)
3) support ops leadership oversight without requiring them to live in Telegram

---

## 1) Principles

- **Mobile-first**: works on a phone; desktop is a bonus.
- **Read-only by default** in v0.1 (control plane). Actions still happen in Telegram.
- **Evidence-linked**: every metric can drill down to underlying tasks/candidates and their evidence refs.
- **Deterministic metrics**: computed from stored events/timestamps (no LLM needed).
- **Comparability**: site vs site, week vs week, category breakdowns.

---

## 2) Primary audiences

1) **Owner / Ops Director** (multi-site): wants “are we winning?”
2) **GM** (single site): wants “what’s stuck and why?”
3) **Head Chef**: wants BOH issues and staffing/maintenance follow-ups status
4) **Provider (you)**: wants to prove value and spot config/setup problems (without becoming triage)

---

## 3) Core metric definitions (must be precise)

### 3.1 Tasks Created
Count of Task objects created within date range.

- Source breakdown:
  - created_from_shift_report
  - created_from_telegram_tag
  - created_from_email_to_task
  - created_from_finance_alert
  - manual_create

### 3.2 Tasks Completed
Count of Task objects with status transitioned to DONE within date range.

### 3.3 Median Time to Complete (TTC)
For tasks completed in the range:
- `TTC = completed_at - created_at` (hours)
Compute:
- median
- p90

Breakdowns:
- by site
- by category
- by owner

### 3.4 Overdue Rate
For tasks with a due date:
- overdue if `now > due_at` and status != DONE/CANCELLED
Compute:
- overdue count
- overdue % of open due-dated tasks

### 3.5 Backlog Size
Count of open tasks (status OPEN or BLOCKED).

Breakdown:
- by site, category, owner

### 3.6 Blocked Rate
- tasks in BLOCKED / total open tasks

### 3.7 Triage Backlog
Count of TaskCandidates with status NEW (not triaged).

### 3.8 Time to Triage (TTT)
For candidates converted into tasks:
- `TTT = task.created_at - candidate.created_at`
Compute:
- median
- p90
Breakdowns:
- by triage owner role (GM vs Head Chef)
- by site/category/workstream

### 3.9 Reassignment Rate
- `reassignment_requests_opened / tasks_assigned` (within range)
Also track:
- median time to resolve reassignment request

### 3.10 Cadence Compliance (optional v0.1)
- shift reports submitted on time / expected
- average submission time
- FOH vs BOH section completion

This supports “operational discipline” claims.

---

## 4) Baseline (“before Hospo‑OS”) comparison (practical approach)

True pre/post comparisons are hard without historical task systems.

v0.1 approach options:
- **Option 1 (default):** show improvement over time after adoption:
  - Week 1 vs Week 4 metrics (TTC, overdue rate, backlog)
- **Option 2:** provider enters a baseline estimate during onboarding (optional):
  - “Typical weekly follow-ups: X; completion time: Y days”
  - stored as a “baseline note” for narrative reporting

We do not require perfect baseline data in v0.1.

---

## 5) Dashboard pages (v0.1 minimum)

### Page A — Executive Overview (Tenant level)
Cards:
- Tasks created (7d, 30d)
- Tasks completed (7d, 30d)
- Median TTC (7d, 30d)
- Overdue count
- Triage backlog
- Blocked tasks count

Charts (simple):
- Tasks created vs completed per week (line or bar)
- Overdue trend per week
- Median TTC per week

Filters:
- date range
- site (multi-select)
- category
- owner

Drill-down:
- tap any number → opens filtered task list.

### Page B — Site Health (per site)
Cards:
- open tasks (by category)
- overdue tasks
- blocked tasks
- triage backlog (GM vs Head Chef)
- reassignment requests open

Lists:
- Top 10 overdue tasks (with owner, due date, category)
- Top 10 blocked tasks (with blocker note)
- Candidates waiting triage

### Page C — Triage Performance (GM/Head Chef)
Cards:
- candidates received
- candidates triaged within 24h (%)
- median time-to-triage
- overflow candidates count
- safety candidates not triaged within SLA (count)

List:
- “Oldest untriaged candidates”

### Page D — Task Performance by Person
Table:
- owner
- tasks assigned
- tasks completed
- median TTC
- overdue rate
- blocked rate
- reassignment requests count

Purpose:
- identify bottlenecks and coaching opportunities.
Risk note:
- must be framed as operational improvement, not “public shaming” — access controlled.

### Page E — Cadence Reporting (optional v0.1)
Cards:
- shift reports expected vs submitted
- on-time rate (submitted before 02:00)
- FOH/BOH completion rates
- avg time to submit
- follow-ups volume per service
- overflow frequency

Charts:
- follow-ups per shift trend
- % shifts with 0 follow-ups (context)

---

## 6) Drill-down views (essential)

### 6.1 Task List view
Columns:
- title
- site
- category
- workstream
- owner
- due/check-in
- status (open/blocked/done)
- attachments indicator
- created_from (source)

Click task opens Task Detail.

### 6.2 Candidate List view
Columns:
- title_draft
- site
- category_suggested
- workstream
- triage_owner
- age (hours/days)
- safety flag
- overflow flag

Click candidate opens Candidate Detail.

### 6.3 Task Detail view (read-only)
Shows:
- title, description
- owner, requester, due/check-in
- status history (audit events)
- evidence refs + attachments
- checklist items
- reassignment requests (if any)

CTA:
- “Open in Telegram” deep link (if available).

---

## 7) Data requirements (what tables/fields must exist)

From Action Hub:
- tasks table with created_at, completed_at, due_at, status, owner, category, site, source
- candidates table with created_at, triaged_at or linked task created_at
- reassignment_requests table
- audit_events table

From Cadence:
- shift_report_instances with expected vs submitted timestamps
- followup_bullets count per instance
- section completion flags

---

## 8) Access control (RBAC considerations)

Roles:
- Owner/Ops Director: tenant-wide
- Ops Manager: tenant-wide (if configured)
- GM/Head Chef: site-level
- Provider: tenant-wide but read-only, or limited to setup/troubleshooting

Sensitive page:
- “Task Performance by Person” should be restricted to senior roles.

---

## 9) Output formats (v0.1)

### 9.1 Web pages
Mobile-first dashboard pages described above.

### 9.2 Scheduled PDF/Email digest (optional)
Weekly “Ops Summary” PDF/email:
- same key stats + top overdue/blocked items by site.
(If you want Telegram-only in v0.1, defer this.)

### 9.3 Export
CSV export from list views (tasks/candidates) for ops analysis.

---

## 10) Acceptance criteria (what “done” means)

1) Executive Overview loads in <3s for a typical tenant (1–10 sites).
2) Every top-level metric is drillable to the underlying tasks/candidates.
3) Time-to-complete and time-to-triage metrics match audit events within ±1 minute.
4) Filters work across all pages (site/category/date/owner).
5) RBAC prevents junior users seeing individual performance page.

---

## 11) Open items (decide later)
- Whether to include “before Hospo‑OS baseline” as an onboarding input.
- Whether to generate PDF/email reports in v0.1.
- Whether to include cost metrics (LLM spend) on the dashboard (useful for provider).

---

*End of dashboard spec.*


---

## Addendum 2026-01-27 — History views, deep links, and source context
### 1) History views (reduce “Where did it go?” panic)
Dashboard must support:
- **Completed tasks** view (filter by site, assignee, date range, category)
- **Dismissed alerts** view (filter by source agent, severity, date range)
- **Handled candidates** view (accepted/dismissed)
These views provide the canonical record when Telegram lists show only active items.

### 2) Deep links used by Telegram
Provide stable URLs that Telegram buttons can open:
- `/tasks/<task_id>` (task detail)
- `/tasks?status=completed` (completed list)
- `/alerts?status=dismissed` (dismissed alerts)
- `/shift-reports/<shift_report_instance_id>` (shift report detail)

### 3) Source continuity: Shift report → task
Task detail view must show:
- “Source: Shift report <date/service/site>” with a link to the shift report detail.
- Evidence bundle excerpts/snippets where available.

### 4) Provider SuperAdmin view (onboarding ops)
A minimal Provider-only view lists tenants and shows:
- Connector health (Xero/Toast/OpenTable/Email/Telegram)
- Last sync timestamps
- Last error summaries
- Cleanroom gate status

- Ability to click into tenant detail for connector troubleshooting
