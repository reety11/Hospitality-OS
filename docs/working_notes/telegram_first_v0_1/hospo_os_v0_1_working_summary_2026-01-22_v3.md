# Hospo-OS v0.1 — Working Summary (as of 2026-01-22) — v3

This file summarises the current agreed direction and the open questions we’re still exploring, so we don’t lose context.

---

## 1) Canonical context (from core pack)

### Non-negotiables
- Hospo-OS is an **overlay**: it does **not replace** POS / reservations / inventory / accounting / workforce tooling.
- **Humans in the loop**: approvals are normal; automation is guarded.
- **Deterministic first**: calculations and “numbers” come from BigQuery/SQL + deterministic logic; LLM is used for summaries/structuring under strict schemas and **must not invent**.
- **Config is canonical**: thresholds and “golden rules” live in config schemas, not prose.

### Existing agents already in the pack
- **Action Hub** (`action_hub`) has a v0.1 PRD and schemas.
- **Virtual Controller** (`virtual_controller`) is the finance agent. **Overhead Sentinel is included inside Virtual Controller** (decision D-023 in the pack).

---

## 2) Confirmed v0.1 product modules

You want a v0.1 product that contains:

1) **Action Hub**
2) **Virtual Controller + Overhead Sentinel** (inside Virtual Controller)
3) **Cadence Engine** (Forecast / Shift Reporter / End-of-Week Review)
4) **Organisational Memory**
   - Ops narrative + SOPs/handbooks
   - Structured + semantic search
   - Manager chat (“fridge is leaking, what do i do?”)

Additionally: **Onboarding Agent** is needed (provider-led onboarding and clarification loops).

---

## 3) Confirmed v0.1 choices (you answered)

- Reservations integration first: **OpenTable**
- Chat access: **Managers only**
- Task drafting LLM step location: **inside Action Hub** (requires Action Hub PRD version bump from v0.1)
- Cadence default granularity: **Day + Service**, with per-site overrides enabled

### Xero onboarding scope (v0.1)
- Xero onboarding is **hugely important** for Virtual Controller.
- Onboarding model: **provider-led first**, then ask client if needed.
- Import window for onboarding analysis: **12 months**
- Categorisation depth: **Supplier + line item** (where line item detail exists)
- Category taxonomy: **fixed core standard set**, with optional tenant custom tags
- Clarification routing: defaults apply (provider first; then GM/Ops via chat)

---

## 4) “Plain English” scope confirmation — Approved checklist

You approved the following v0.1 scope statements (all “yes”):

1. Provider-led onboarding includes Toast + OpenTable + Xero + doc upload + service periods.
2. Xero onboarding includes 12-month mapping workflow with supplier + line-item suggestions and an ambiguity queue.
3. Clarifications go to provider first, then to client via chat only when needed.
4. Action Hub uses LLM to draft candidate fields, but does **not invent due dates** without support or user choice.
5. Cadence forecast is day+service, shows evidence, and uses booking pace.
6. Shift reports are every service and voice-first.
7. Shift reports and weekly reviews can generate Action Hub candidates (v0.1).
8. Memory chat is managers-only and answers with citations from your docs.
9. Search works both structured + semantic across ops narratives and docs.
10. Auto-ordering / auto rota changes are out of v0.1.

---

## 5) Booking pace concept (Cadence Engine)

Purpose: avoid systematic under-forecasting when forecasts are made before reservations “pick up”.

- At forecast time (e.g., Thursday), system considers:
  - **on-the-books bookings now**
  - **typical pickup curve** from now to service day
- UI should show “Booked now / Expected pickup / Expected final booked”.
- Used deterministically as an adjustment driver in forecast suggestion.

---

## 6) Messaging-first strategy exploration (Telegram)

### Why this matters
Hospitality teams are mobile and time-poor; messaging with buttons + voice can be a primary control surface.

### What we believe can be messaging-native
- Task creation, allocation, approvals, reminders, completion
- Invoice/supplier clarification questions
- Shift reports and weekly review prompts (text or voice)
- “Create action” flows from reports and from Memory chat

### What likely needs a page/dashboard (even if mobile-first)
- Forecast grid editing and version comparisons (dense table-like UI)
- Admin/oversight, audit logs, RBAC configuration, onboarding setup

### Proposed operating principle
- **Messaging = interaction layer**
- **Dashboard = audit/control plane**
- **Action Hub = system of record** for tasks/candidates regardless of channel

---

## 7) Telegram task inbox concept (per person)

- Each staff member has **one DM thread with the bot** as their personal task inbox.
- Tasks, reminders, and completion prompts can be sent to individuals.
- Tasks should be clearly labelled by **site** and **category**.
- Multi-site users can have one combined inbox; chat can support **filters by site**.

Open item: routing basis still under discussion (role-based vs function-based as primary).

---

## 8) Preventing “lost” work (snoozed clarifications, etc.)

Key idea: **do not rely on chat history**. Any non-urgent item must become a first-class object with:
- owner
- state
- next check-in date (`next_due_at`)
- escalation rules if ignored or repeatedly snoozed

This applies to finance clarifications and any “waiting/snoozed” work.

---

## 9) Variable responsibility for recurring tasks (e.g., shift reports)

We discussed patterns to handle “not always the GM”:

- **Duty claim model**: bot asks “who’s duty for Dinner?”; first tap claims responsibility.
- **Whoever closes model**: at end of service, first person to tap “Start report” owns it.
- **Role pool model**: send prompt to a small pool (GM/AGM/FOH lead); first “Me” takes it.
- **Rota integration model**: longer-term; still allow an override confirmation.

No decision locked yet; we’re exploring feasibility and best fit.

---

## 10) Oversight (Owner/Ops Director)

Telegram alone is not ideal for deep oversight; best pattern:
- **Web dashboard** for overview (filters, overdue, by site/owner/category)
- **Telegram digests** for at-a-glance + quick actions + deep links to dashboard views

---

## 11) Build feasibility (solo founder + coding agent)

You’re concerned about building a robust task platform + UI as a layman.

Current direction:
- Build a **robust Action Hub backend** with strict schemas and a small set of operations.
- Use **Telegram** as the primary UI early to avoid heavy web UI scope.
- Add a **minimal web UI** (list + filters + audit) using components (e.g., shadcn/ui) once backend contracts are stable.
- Consider kanban later; list views first reduces complexity.

---

## 12) Voice input strategy (speech-to-text)

Voice is a major UX win in hospitality but creates cost + latency constraints.

### Key points
- Telegram has client-side voice transcription features for users, but bots should not depend on that for reliable structured ingestion.
- Proposed v0.1 approach: server-side transcription (e.g., Whisper/faster-whisper) used only inside explicit “voice flows” (shift report, weekly review, optional task update voice).
- Use **async UX** to hide transcription latency:
  - acknowledge instantly (“Got it”)
  - transcribe in the background
  - deliver structured draft later for confirmation

### Pipelined shift report idea
To mask latency further, collect multiple short voice answers (e.g., 4 sections) back-to-back:
- user records section 1, then section 2, etc.
- earlier sections are transcribed while user records later sections
- final draft appears after the last section, with low perceived delay

### Cost controls
- cap voice note length (per section)
- monthly transcription budget per tenant
- transcribe only in allowed flows (configurable)

---

## 13) Preventing bot prompts being buried in busy group chats

Operational reality: the managers group will have constant back-and-forth. Bot prompts can get buried.

### Proposed techniques
- Ask users to **pin** the Hospo-OS bot DM and the site managers group (user-controlled).
- Use **inline buttons** for quick actions so users don’t have to type.
- Use **temporary pinning** in the managers group for time-critical prompts:
  - Bot posts “Shift report due — who’s doing it?” with buttons.
  - Bot pins the message until someone claims it.
  - When claimed, bot auto-unpins.

Alternative pattern: a single pinned “Site Control Panel” message with buttons (updated over time), to avoid pin/unpin churn.

---

## 14) Button-driven flows and “scrollable” task lists in Telegram

### Inline buttons + message editing (pagination)
- A user can tap “My tasks”.
- Bot sends one message with 1–5 tasks and buttons like Prev/Next/Open.
- When the user presses Prev/Next, the bot **edits the same message** to show the next page (avoids chat spam).

### Task-specific actions
- From the list message, user taps “Open”.
- Bot shows task detail mode with buttons:
  - Complete / Snooze / Add update / Blocked / Reassign / Add photo / Back.
- Button presses are callbacks; free-text or voice updates can be captured as a follow-up prompt in DM.

Design note: to avoid confusion, the system should maintain a lightweight per-user “active flow state” when it’s waiting for a typed/voice update.

---

## 15) Checklists (lightweight subtasks) — discussion direction

Subtasks are valuable for multi-step, cross-role work (maintenance, marketing launches), but full “subtask objects” add a lot of complexity.

### Proposed v0.1 approach
- Support **task checklists** (optional, capped) inside a task.
- Checklist items can be optionally “assigned” to a **person or role**.
- Checklist items do **not** become full tasks with their own due dates/escalations in v0.1.

### Avoiding missed responsibilities
If checklist items are assignable, contributors must not miss them.

Proposed inbox model in Telegram:
- Provide a single DM view like **“My To-Do”** that includes:
  - **Tasks I own**
  - **Steps assigned to me** (checklist items)
- Also send an immediate DM when a checklist item is assigned.
- Reminders apply to any item a person is accountable for (owned tasks + assigned checklist items).
- Task owners can see “Waiting on others” / “Blocked” status and nudge or reassign.

This keeps lists clean while ensuring important assigned steps don’t get missed.

---

## 16) What’s next (not started yet)

### New agent PRDs to produce (v0.1)
- `cadence_engine` (forecast, shift reports, weekly review)
- `org_memory` (docs ingestion, semantic index, chat with citations, “create action”)
- `onboarding` (provider-led setup, connector checks, Xero mapping workflow, ambiguity queue, chat clarifications)

### Action Hub PRD update
- New version (e.g., v0.2) to add **LLM task-drafting step** inside Action Hub while preserving guardrails:
  - evidence quotes
  - confidence per field
  - no invented due dates
  - deterministic routing

### Product-level planning artifact (recommended)
- A “v0.1 Product Release Plan” tying together:
  - included agents + PRD versions
  - integration cutline (Toast + OpenTable + Xero)
  - messaging vs dashboard responsibilities
  - acceptance / demo scripts

---

## 17) Open discussion topics we were exploring
- Messaging-first design details:
  - DM-first vs group-first usage patterns
  - Orchestrator behaviour across multiple individuals and groups
  - Staff onboarding to chat (deep links, role verification)
  - Profitability (cost gating for STT + embeddings; WhatsApp pricing later)
- Task routing philosophy (role vs function primary) — still open.
- Exact approach for recurring/dynamic ownership (duty claim vs whoever closes vs pool vs rota).

---

*End of summary.*
