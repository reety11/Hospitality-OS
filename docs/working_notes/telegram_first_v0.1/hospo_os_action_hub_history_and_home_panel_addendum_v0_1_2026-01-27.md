# Action Hub — Home Panel, History, and “Where did it go?” Guardrails (v0.1 Addendum)
**Date:** 2026-01-27  
**Status:** Proposed to incorporate into v0.1.4 pack

This addendum addresses the UX failure mode where items “disappear” from Telegram lists after being handled.

---

## 1) Key principle
Telegram is the **primary interaction UI** for **active work** (NEW/READ alerts, open tasks, triage), but **not the system of record for history**.

Therefore:
- Telegram list views should default to **active/unhandled** items.
- Web dashboard provides **history views** (completed tasks, dismissed alerts, handled candidates, shift report archive).
- Telegram provides **confirmations + undo windows** to reduce panic.

---

## 2) Home Panel mechanics (DM)
### 2.1 What the Home Panel is
- A **pinned DM message** (one per user) containing the main action buttons.
- The bot edits this message to update badge counts (My To‑Do, Inbox counts) when needed.

### 2.2 What the Home Panel is NOT
- It is not “always at the bottom”. Telegram does not support persistent inline keyboards across the chat input.
- Pinned means “always accessible”, not “last message”.

### 2.3 Recovery behaviour
If the pinned Home Panel message is missing (deleted/unpinned):
- Bot recreates it on `/start` or when user taps any deep link.
- Bot attempts to pin it again (if permissions allow) and logs an audit event.

---

## 3) “Where did it go?” guardrails
### 3.1 Confirmation message after handling
After the user performs a handle action that causes an item to drop out of the active list (e.g., Task Completed, Alert Dismissed), the bot sends a short confirmation DM:

Example:
- “✅ Marked complete: Fix ice machine”
Buttons:
- **Undo** (available for a short window)
- **View history (web)** (deep link)

### 3.2 Undo semantics
Undo is allowed only within a configurable window (default 10 minutes):
- Task: Completed → Open (reopen)
- Alert: Dismissed → READ (unhandled) OR NEW (if never opened)

Undo events are audited.

### 3.3 Web history deep links
The dashboard must support deep links for:
- Completed tasks (filter by site/person/time range)
- Dismissed alerts (filter by agent/severity/time range)
- Task detail view (including evidence bundle)
- Shift report archive + shift report detail view

Telegram uses these links when:
- user taps “View history (web)”
- user taps “View source report” from a task created from shift report follow-ups

---

## 4) Training / onboarding note (operator-facing)
During onboarding, explicitly explain:
- “Telegram shows active items. Completed/dismissed history is in the dashboard.”
- “Undo is available briefly if you acted by mistake.”

---

*End of addendum.*
