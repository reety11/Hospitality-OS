# Action Hub v0.1 — Plain-English Agreement Draft (2026-01-23) — v2

This document captures what you’ve agreed so far about **how Action Hub should work** (Telegram-first), and what decisions are still open.

It is intended to prevent drift before we produce a final “implementation contract”.

---

## 1) What Action Hub is (agreed)
- Action Hub is the **system of record for work**: tasks, task candidates, checklists/steps, updates, attachments, audit history.
- Telegram is the **primary interaction UI** in v0.1.
- **DM-only notifications** in v0.1 (no group task spam).

---

## 2) Feeds into Action Hub (agreed + open additions)

### Confirmed feeds
- Shift reports (specifically the **Follow-ups / Actions** section).
- Virtual Controller outputs (finance alerts/clarifications).
- Telegram messages where the bot is tagged / explicitly invoked.
- Memory chat “Create action”.
- Manual task creation (explicit “create task” action).

### Additional feeds discussed
- **Email-to-task**: should be supported as a capture/triage feed (see section 2.1).
- Meeting notes: SHOULD overall, but **not v0.1** (pending recording/transcript approach).

### 2.1 Email-to-task (v0.1 recommended approach)
**User experience**
- User forwards an email to a tenant-specific capture address (e.g., `tenant_x@...`) and optionally adds a short instruction:
  - in the email subject prefix: `ACTION:` / `FYI:` / `QUESTION:`
  - or in the first line of the forward: “Please chase credit note” (optional)

**System behaviour (default)**
- Creates a **TaskCandidate**, not a task, unless the forward is explicitly marked as “create task”.
- Stores the email body + attachments as evidence refs.
- Optional LLM use:
  - only if the user includes an explicit instruction OR the candidate triage view requests a “summary”
  - otherwise keep it deterministic (extract sender, subject, date, attachment presence).

**Packaging / pricing suggestion**
- Treat email-to-task as **native** v0.1 functionality (high value, low marginal compute if LLM is gated).
- Use a fair-use budget/limit (configurable) rather than charging per email by default.

---

## 3) Candidate vs Task creation (agreed direction + open policy)

### Agreed
- **Manual task creation** should create a **task immediately** (no confirmation required).
- LLM can draft titles/categories/owners **only when grounded in evidence** (no invention).
- Due dates must not be hallucinated.
- Provider should not be required to triage.

### Open policy: source + confidence gating (to finalise)
You proposed a good model:
- Some feeds are “high intent” (e.g., bot tagged) and could become tasks faster.
- Some feeds are “low confidence” (e.g., long-term trend inference) and should remain candidates.

### Current v0.1 default direction (agreed)
- **Bot-tagged Telegram message** → bot sends the tagger a **DM** with a draft task card for 1-tap confirmation:
  - Create task / Edit / Cancel
- Optional: bot posts a minimal group acknowledgement (see section 3.1).

#### 3.1 Group acknowledgement when bot tagged (optional)
- If bot is tagged in a group, it should **DM the tagger** for confirmation.
- Optionally, the bot sends a short group message:
  - “✅ Captured — sent to {tagger} for confirmation.”
- This acknowledgement should be rate-limited and ideally auto-deleted after a short time (if permissions allow).

---

## 4) Triage responsibility (agreed)
- **Provider does not triage tasks**. After onboarding, provider involvement should be minimal.
- Triage should be internal to the client.

Open: exact mapping per category/site:
- “Kitchen” candidates → Head Chef triage
- “FOH/ops” candidates → GM/AGM triage
- “Finance clarifications” → Finance contact triage (or GM fallback)
- “Maintenance” → Facilities contact if present, else GM fallback

---

## 5) Who can create tasks directly (agreed)
- v0.1 default: **Managers-only** can create tasks directly.

Non-manager input:
- Non-managers can surface issues via chat and shift report inputs, but these become candidates routed to a manager triage queue.

---

## 6) Due dates and check-ins (agreed)
- A task can have:
  - a **due date**, OR
  - **no due date**, but then it must have a **check-in date** so it resurfaces.

---

## 7) My To‑Do inbox (agreed)
- Users have **one combined list** in Telegram DM:
  - tasks they own
  - steps/checklist items assigned to them
- It must clearly label when a step belongs to a different owner’s main task.
- List should be paginated using **editable/paginated messages** (Prev/Next/Open).

---

## 8) Checklists (agreed)
- Tasks can include checklists (steps).
- Steps can be assigned to a person/role.
- Steps are **not full tasks** in v0.1.

---

## 9) Snooze (agreed)
- Snooze is allowed for candidates, tasks, and steps.
- Snooze must always have a “return time” so items resurface.

---

## 10) Updates and attachments (agreed + expanded)

### Updates
- v0.1 task updates are **text only** (keep voice for shift reports first).
- Easy to upgrade later to voice for tasks.

### Attachments (important feature)
- Task creation and task updates should allow attachments:
  - photos, documents, screenshots
- If a task is created from a Telegram message:
  - the original message (and any attached media) becomes an **evidence attachment** automatically.
- In Telegram task list:
  - show an indicator “📎 attachments” (count if known)
  - provide a “View attachments” button in task detail

Storage plan (v0.1 direction):
- Save attachments in canonical cloud storage (tenant/site partitioned) and store metadata refs in the database.
- Preserve Telegram file identifiers as additional retrieval handles where helpful.

---

## 11) LLM boundaries (agreed, with one open item)

### Agreed
- LLM can:
  - draft candidate/task fields from text (title/category/owner when clear)
  - summarise for triage
- LLM must not:
  - invent due dates
  - invent owners when not clearly implied

### Open
- Whether certain “high intent + high confidence” sources can auto-create tasks without a confirm tap.
Current v0.1 stance: **confirm tap required** (minimises erroneous tasks).

---

## 12) Notifications (agreed)
- **DM only** in v0.1.

---

## 13) Reassign / “Not mine” handling (agreed need + proposed default)

### Why it’s needed
A user may receive a task they don’t believe is theirs.

### Proposed v0.1 mechanism
- In task detail, user can press: **Request reassignment**
- Bot asks for a reason (short text).
- The request routes to:
  1) the task creator/requester (if known), otherwise
  2) the category triager for that site (GM/Head Chef mapping), otherwise
  3) GM fallback

The triager receives a DM card with buttons:
- Keep assigned
- Reassign (choose person/role)
- Convert to checklist step under another owner
- Cancel task (if inappropriate)

The reassignment request becomes an audit event. Reminders can be paused until resolved (optional).

---

## 14) Analytics / proof the product is working (agreed requirement)
You want a simple dashboard/report (mobile-first web control plane) showing:
- tasks created vs completed over time
- median time-to-complete
- overdue rate / backlog
- breakdown by site/category/assignee
- (optionally) “before vs after Hospo‑OS” baseline if obtainable

This is both:
- evidence of value to clients
- a way to spot blockers / slow completion patterns

---

## 15) Remaining open decisions (next discussion)
1) Category → triager routing table (initial default mapping).
2) Email-to-task: exact UX (subject prefix vs first-line instruction) + fair-use limits.
3) Whether reminders pause during “request reassignment” state.

---

*End of draft.*
