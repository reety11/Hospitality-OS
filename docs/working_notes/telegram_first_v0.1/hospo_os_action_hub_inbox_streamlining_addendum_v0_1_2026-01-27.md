# Action Hub — Inbox Streamlining Addendum (v0.1, Telegram-first)
**Date:** 2026-01-27  
**Status:** Working addendum (UX simplification; approved)

This addendum streamlines the Telegram Action Hub UX to reduce operator friction while preserving backend functionality.

---

## 1) Core principle: two surfaces only
In Telegram **DM**, every user should only need to understand:

1) **To‑Do** — “things I must do” (Tasks assigned to me)  
2) **Inbox** — “things I must decide / review” (Review items + Alerts)

No other first-class navigation surfaces are required in v0.1.

---

## 2) Home Panel (DM) — canonical entry point
The bot maintains a **pinned Home Panel** message in the user’s DM with buttons:

- **To‑Do**
- **Inbox**
- **Create Task** (Managers only)
- **Help**

Notes:
- Commands exist as fallbacks (e.g. /todo, /inbox) but are not required.
- The system should not rely on users typing free text in the DM; text entry should only be requested inside a prompted flow.

---

## 3) Inbox has two tabs
Inside **Inbox**, the bot shows a paginated list in a single editable message with two tabs:

- **Review** (needs a decision to become/modify a Task)
- **Alerts** (agent-generated signals; must Open before Create task)

### 3.1 Review tab includes (unified queue)
**Review = everything that needs sign-off** (regardless of source). This merges what some docs called “confirmations”, “candidates”, and “triage”.

Review items can include:
- **Draft Task Cards** created by bot-tagged messages or email-to-task (pending confirmation)
- **Shift report follow-up candidates** (from Cadence) requiring triage → task creation
- **Reassignment requests** (“Not mine”) that require a manager/triager decision
- (Optional) other reviewables (future): meeting-note candidates, trend suggestions

### 3.2 Alerts tab includes
Alerts are **agent outputs** (Virtual Controller, Margin Guardian, Cadence reminders, etc.). Alerts are not tasks; users may read and then optionally create a task.

---

## 4) List view behaviour (Inbox and To‑Do)
- The list view shows **multiple items per page** (default 3–5).
- Users open an item via numbered buttons (Open 1 / Open 2 / …).
- **Back** returns to the list (supports scanning multiple items before acting).

---

## 5) Reassignment (“Not mine”) behaviour
Two scenarios:
1) **A task is assigned to a user** → it appears in **To‑Do**.
2) **A user requests reassignment** → it appears as a **Review item** for the triage owner(s).  
   Once approved/changed, the task assignment updates deterministically and the new assignee sees it in To‑Do.

---

## 6) Message header convention (Telegram)
To reduce cognitive load, every list item/card begins with a type prefix:

- **TASK:** + due/check-in
- **REVIEW:** + what decision is needed
- **ALERT:** + severity + “Data updated as of …”

---

## 7) Non-goals for v0.1
- No separate “Drafts inbox” surface.
- No separate “Triage screen” surface in Telegram.
- No free-text “chat with the bot” in Action Hub DM (outside prompted flows).

---
