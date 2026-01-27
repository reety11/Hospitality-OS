# Action Hub — Alerts Inbox Contract Addendum (v0.1.1, Telegram-first)
**Date:** 2026-01-27  
**Status:** Working addendum (supersedes v0.1 addendum sections on Home Panel)

This addendum defines **Alerts** handling inside the unified Telegram **Inbox** UX.

---

## 1) Placement in UX (important)
- Users reach Alerts via **DM Home Panel → Inbox → Alerts tab**.
- The Home Panel is limited to **To‑Do / Inbox / Create Task / Help** (no separate “Triage” button).

The overall UX is defined in:
- `hospo_os_action_hub_inbox_streamlining_addendum_v0_1_2026-01-27.md` (canonical UX simplification)

---

## 2) Alerts are not tasks
- Alerts are agent-generated signals.
- Users may read alerts without acting.
- Users may create tasks **only after Open** (default policy).

---

## 3) Inbox list view (Alerts tab)
- Shows multiple alerts per page (3–5), paginated with Prev/Next.
- Each row includes:
  - **ALERT:** title
  - severity (info/warning/urgent/safety)
  - **Data updated as of** timestamp
  - site label (if multi-site)

Buttons:
- Review | Alerts (tabs)
- Prev / Next
- Open 1..N
- Filter: Site (optional)

---

## 4) Alert detail view (Open)
Displays:
- title
- severity
- key evidence snippets
- “Data updated as of …”
- evidence links (signed URLs / dashboard deep links)

Buttons:
- **Create task**
- **Snooze**
- **Dismiss** (only if allowed by severity/policy)
- **Assign** (send to another user to decide)
- **Back** (returns to list; marks NEW→READ only)

---

## 5) Notification behaviour
- Alert creation sends a single DM notification (quiet-hours aware).
- If multiple alerts arrive, send one bundled “You have X new alerts” DM with button to open Inbox.
- P1 unread reminder is configurable and enforced via `tenant_config.agents.action_hub.alerts_inbox`.

---
