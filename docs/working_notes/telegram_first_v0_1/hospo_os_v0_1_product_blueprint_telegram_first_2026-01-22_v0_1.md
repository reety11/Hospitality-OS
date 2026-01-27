# Hospo‑OS v0.1 — Telegram‑First Product Blueprint + Critical Review (2026‑01‑22)

This document “puts it all together” into one coherent v0.1 system that you can pitch to clients, then reviews it critically to surface gaps and mitigations.

**Positioning (plain English):**  
Hospo‑OS v0.1 is a **Telegram‑first operating layer** for restaurants that turns day‑to‑day messages and ops rhythm into **owned actions**, backed by real numbers (POS + reservations + accounting) and a searchable memory of what happened and why.

---

## 1) v0.1 product pillars (what we’re building)

### A) Telegram‑based UI (primary interaction)
- Telegram is the **primary interaction UI** for site teams: tasks, prompts, quick replies, voice capture.
- Mobile web dashboard exists as a **control plane** (admin, audit, dense UIs like forecast grid).

### B) LLM‑supported Action Hub (work system of record)
- Captures actions from Telegram + other agents.
- Uses LLM to **draft** structured task fields (title/category/suggested due date) with evidence.
- Humans stay in the loop: candidates → triage → tasks; no invented deadlines.

### C) Virtual Controller + Overhead Sentinel (finance)
- Reads Xero (read‑only), ingests invoices, detects missing/duplicate/unusual overheads.
- Produces evidence‑backed clarifications and action candidates.

### D) Cadence Engine (weekly forecast + shift report + weekly review)
- Weekly forecast suggestion + approval loop.
- Every service shift report (voice‑first, low friction).
- End‑of‑week review with variance commentary prompts.

### E) Central Memory (structured + semantic)
- Stores operational narratives (reports, reviews, resolution notes) + docs (SOPs/handbooks).
- Supports structured search + semantic search.
- “What do I do?” chat for managers with citations + “create action” button.

---

## 2) Confirmed v0.1 decisions already agreed

- Segment: UK premium casual/fine dining, 1–10 sites.
- Integrations first: **Toast + OpenTable + Xero**.
- Cadence: default forecast granularity is **Day + Service** (site override allowed).
- Managers only: chat/search features restricted to **managers**.
- Action Hub: LLM task drafting happens **inside Action Hub** (requires Action Hub PRD version bump).
- Xero onboarding: provider‑led, 12‑month lookback, supplier + line item mapping, standard taxonomy + optional tenant custom tags.

---

## 3) Core interaction surfaces in Telegram (single site model)

The design principle: **groups are for visibility + claiming; DMs are for accountability + data capture**.

### 3.1 DM with Hospo‑OS bot (per user)
This is the “personal operating console”:
- **My To‑Do** (owned tasks + assigned steps)
- task actions: complete / snooze / blocked / reassign / add note / add photo
- shift report & weekly review capture (voice/text)
- clarify finance questions (buttons + short reply)
- ask SOP/memory (“what do I do?”) + create action

### 3.2 Site managers group (per site)
This is the “site control room”:
- claim duty / who completes shift report
- time‑critical prompts (optionally pinned until claimed, then unpinned)
- short summaries of submitted reports (optional)
- emergency broadcast only (kept minimal)

### 3.3 Leadership/oversight group (optional per site/tenant)
For owner/ops director:
- daily/weekly digest: overdue, blocked, high‑severity issues
- escalations (missed shift report, safety issue overdue, finance blockers)
- approvals (forecast, if configured)

> Note: We can start with DM + Managers Group only, then add leadership group if needed.

---

## 4) Core objects (what the system stores)

To prevent “chat history as memory”, everything important is a durable object:

### 4.1 Action Hub
- **TaskCandidate**: suggested work item requiring triage/confirmation
- **Task**: owned work item with lifecycle (open → done)
- **ChecklistItem** (lightweight subtasks): optional steps inside a task; may be assigned to a person/role
- **TaskEvent / Audit Log**: every change recorded
- **Attachment**: photos, invoice pdf links, audio, transcripts

### 4.2 Cadence Engine
- **Forecast**: versioned (draft/submitted/approved/sent back); per site, per day/service
- **ShiftReport**: per site, per service instance; includes structured fields + narrative + transcript
- **WeeklyReview**: per site (or tenant); variance prompts + narrative

### 4.3 Virtual Controller
- **Invoice** (ingested)
- **SupplierMapping / CodingRule** (approved mapping memory)
- **FinanceAlert / Clarification** (a “work request” that routes into Action Hub)

### 4.4 Central Memory
- **Document** (SOP/handbook) with versioning + access scope
- **MemoryEntry** derived from reports/tasks/resolutions (structured fields + narrative + embeddings)
- **SearchIndex** for semantic retrieval (batch built)

---

## 5) v0.1 end‑to‑end workflows (golden journeys)

### Workflow 1 — Ad hoc issue → owned action (Telegram → Action Hub)
**Trigger:** message/voice in DM or managers group (“walk‑in leaking”, “supplier short”, “need cover”).  
**System:**
- creates candidate (default) or task (only when explicitly confirmed/structured)
- LLM drafts: title/category/suggested due date (only if justified), evidence quote
- routes deterministically by category/site/role mapping
**Outcome:** owner sees it in “My To‑Do”; can complete or ask for more info.

### Workflow 2 — Shift report (every service) with rotating responsibility
**Trigger:** end‑of‑service prompt in managers group: “Dinner report due — who’s doing it?”  
**Mechanism:** first tap “Me” claims responsibility → DM wizard begins.  
**Capture:** 4‑section voice capture (pipelined) to mask latency:
1) Sales/Covers
2) Service notes
3) Kitchen/BOH notes
4) Issues/Follow‑ups
**System:** async transcription + final structured draft → user confirms/edits.
**Outcome:** report saved; follow‑ups become candidates; summary optionally posted to managers group.

### Workflow 3 — Weekly forecast (with booking pace) + approval loop
**Trigger:** forecast due reminder (Telegram) → open mobile page for grid edits.
**System:** preloads evidence (recent sales, covers trends, SPH, prior forecast variance, OpenTable on‑the‑books + expected pickup/pace).
**Outcome:** forecast submitted → approved/sent back → versioned; key notes saved into memory.

### Workflow 4 — Weekly review (variance commentary)
**Trigger:** weekly prompt (Telegram) → DM voice/text commentary.
**System:** prompts only where variances exceed configurable thresholds.
**Outcome:** weekly narrative saved; follow‑ups become candidates.

### Workflow 5 — Finance: overhead anomaly / missing invoice → clarification → action
**Trigger:** Virtual Controller detects anomaly or missing invoice.
**System:** creates finance clarification object → routes into Action Hub candidate → Telegram DM to responsible user with buttons.
**Outcome:** clarification answered (stored); mapping improves; any required follow‑ups become tasks.

### Workflow 6 — “What do I do?” (Memory chat) → SOP answer + create action
**Trigger:** manager asks in DM: “fridge is leaking, what do I do?”
**System:** retrieves relevant SOP text/snippets; responds with steps; offers “Create action” button.
**Outcome:** creates a task candidate with evidence + SOP links.

### Workflow 7 — Oversight (owner/ops director)
**Trigger:** daily digest in Telegram (optional) + web dashboard for deeper review.
**System:** shows counts by site/category; highlights blocked/stuck items (snoozed repeatedly, overdue).
**Outcome:** leadership can nudge/reassign via Telegram and review detail via web.

---

## 6) Checklists / “subtasks” (lightweight, Telegram‑friendly)

### What we’re leaning toward (v0.1)
- A **task can have a checklist** (2–7 items).
- Checklist items can be assigned to a person/role.
- Checklist items are responsibilities, but not full independent tasks in v0.1.

### How we prevent missing work
In DM, default view is **My To‑Do**:
- **Owned tasks**
- **Steps assigned to me** (checklist items)

Also:
- immediate DM sent when a checklist item is assigned
- reminders apply to both owned tasks and assigned steps
- task owner gets “blocked/waiting on others” nudges if steps aren’t done

---

## 7) Voice strategy (wide but controlled)

### Why voice matters
Voice reduces end‑of‑day admin and increases honesty/completeness.

### Risks
- STT cost
- perceived lag
- noisy environments

### Proposed v0.1 pattern
- Voice is supported in **explicit flows** (shift report, weekly review, optional task update voice).
- Use **async UX**:
  - instant acknowledgement
  - background transcription
  - later draft/confirmation message
- Use **pipelining** (multi‑section capture) to mask latency.
- Use strict gating + budgets to protect margin.

---

## 8) Critical review: likely gaps / flaws and how to address them

### 8.1 Telegram adoption + channel friction
**Risk:** some clients resist Telegram; staff already live in WhatsApp.  
**Mitigation:** v0.1 pitch = Telegram‑first (best UX); keep architecture channel‑agnostic so WhatsApp/Slack can be added later.

### 8.2 “Bot can’t DM users who haven’t started the bot”
**Risk:** assignments/reminders fail for users not onboarded.  
**Mitigation:** onboarding must include “start bot via invite link” and a provider/admin approval queue.

### 8.3 Busy group chat buries prompts
**Risk:** shift report claim prompt missed.  
**Mitigation:** pin‑until‑claimed pattern OR pinned control panel message; DM fallback and escalation if unclaimed.

### 8.4 Context mistakes (wrong site/service/date)
**Risk:** tasks/reports created in wrong context.  
**Mitigation:** always display context in cards; require selection when ambiguous; allow “Change site/service” buttons.

### 8.5 Voice latency + cost
**Risk:** slow transcripts → friction; too much STT → margin hit.  
**Mitigation:** async UX, pipelined capture, strict caps, monthly budgets; transcribe only inside explicit flows.

### 8.6 Too many “candidates” and not enough “tasks”
**Risk:** triage backlog becomes work.  
**Mitigation:** keep candidate creation conservative; provide simple triage UX in Telegram; daily digest of untriaged items.

### 8.7 LLM drafting errors (deadline hallucination, wrong category)
**Risk:** mistrust / wrong routing.  
**Mitigation:** evidence quotes + confidence; due dates only if explicit or user-chosen; deterministic routing rules.

### 8.8 Finance privacy / sensitive documents in Telegram
**Risk:** invoice PDFs and financial totals leak into chat.  
**Mitigation:** Telegram shows summaries + secure links; RBAC enforced in web for sensitive documents.

### 8.9 Missing dashboard “control plane”
**Risk:** provider can’t debug; ops director can’t see trends.  
**Mitigation:** keep minimal mobile web: list views, filters, audit logs, onboarding admin, forecast grid.

### 8.10 Onboarding load on you (provider)
**Risk:** you drown in clarification and mapping work.  
**Mitigation:** batch review screens; default mappings; only ask client when confidence low; build “ambiguity queue” as first-class.

---

## 9) What we should lock next (after this discussion)

1) Exact Telegram chat structure per site (DMs + groups + pin strategy).  
2) “Claim duty” mechanism for shift reports (duty claim vs whoever closes vs pool).  
3) “My To‑Do” canonical behaviour (owned tasks + assigned steps, sorting, filters).  
4) Voice policy and budgets (per-tenant config; caps per message).  
5) Minimum web pages for v0.1 (forecast grid, admin, audit, task list filters).

---

*End of blueprint.*
