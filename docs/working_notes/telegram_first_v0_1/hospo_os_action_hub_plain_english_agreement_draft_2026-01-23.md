# Action Hub v0.1 — Plain-English Agreement Draft (2026-01-23)

This document captures what you’ve agreed so far about **how Action Hub should work** (Telegram-first), and what decisions are still open.

It is intended to prevent drift before we produce a final “implementation contract”.

---

## 1) What Action Hub is (agreed)
- Action Hub is the **system of record for work**: tasks, task candidates, checklists/steps, updates, attachments, audit history.
- Telegram is the **primary interaction UI** (DM-first).
- **DM-only notifications** in v0.1 (no group task spam).

---

## 2) Feeds into Action Hub (agreed + open additions)
**Confirmed feeds**
- Shift reports (specifically the **Follow-ups / Actions** section).
- Virtual Controller outputs (finance alerts/clarifications).
- Telegram messages where the bot is tagged / explicitly invoked.
- Memory chat “Create action”.
- Manual task creation.

**Open: potential additional feeds to consider**
- Email-to-task (SHOULD per earlier direction).
- Meeting notes ingestion (SHOULD per earlier direction).
- Forecast “send back” comments / approvals (Cadence Engine).
- Web dashboard “quick add”.

---

## 3) Candidate vs Task creation (agreed direction + open policy)
### Agreed
- **Manual task creation** should create a **task immediately** (no confirmation required).
- LLM can draft titles/categories/owners **only when grounded in evidence** (no invention).
- Due dates must not be hallucinated.

### Open policy: source + confidence gating (to decide)
You proposed a good model:
- Some feeds are “high intent” (e.g., bot tagged) and could create tasks faster.
- Some feeds are “low confidence” (e.g., long-term trend inference) and should remain candidates.

We still need to decide the exact rules for:
- When a “tagged bot message” becomes an immediate task vs a candidate.
- Whether the tagger must confirm the LLM’s interpretation first.

---

## 4) Triage responsibility (agreed)
- **Provider does not triage tasks**. After onboarding, you want provider involvement to be minimal.
- Triage should be internal to the client.

Open: exact mapping per category/site:
- e.g., “Kitchen” candidates → Head Chef triage
- “FOH/ops” candidates → GM/AGM triage
- “Finance clarifications” → Finance contact triage (or GM fallback)

---

## 5) Due dates and check-ins (agreed)
- A task can have:
  - a **due date**, OR
  - **no due date**, but then it must have a **check-in date** so it resurfaces.

---

## 6) My To‑Do inbox (agreed)
- Users have **one combined list** in Telegram DM:
  - tasks they own
  - steps/checklist items assigned to them
- It must clearly label when a step belongs to a task owned by someone else.
- List should be paginated using **editable/paginated messages** (Prev/Next/Open).

---

## 7) Checklists (agreed)
- Tasks can include checklists (steps).
- Steps can be assigned to a person/role.
- Steps are **not full tasks** in v0.1.

---

## 8) Snooze (agreed)
- Snooze is allowed for candidates, tasks, and steps.
- Snooze must always have a “return time” so items resurface.

---

## 9) Updates and attachments (agreed)
- v0.1 task updates are **text only** (keep voice for shift reports first).
- Photos/attachments are supported where useful.

---

## 10) LLM boundaries (agreed, with one open item)
### Agreed
- LLM can:
  - draft candidate fields from text (title/category/owner when clear)
  - summarise for triage
- LLM must not:
  - invent due dates
  - invent owners when not clearly implied
  - auto-create tasks without an explicit policy

### Open
- Whether certain “high intent + high confidence” sources can auto-create tasks.

---

## 11) Analytics / proof the product is working (agreed requirement)
You want a simple dashboard/report (mobile-first web control plane) showing:
- tasks created vs completed over time
- median time-to-complete
- overdue rate / backlog
- breakdown by site/category/assignee
- (optionally) “before vs after Hospo‑OS” baseline if obtainable

This is both:
- evidence of value to clients
- a way to spot blockers/slow completion patterns

---

## 12) The 5 key remaining decisions (next discussion)
1) **Who can create tasks directly?**
   - Managers only (default safe), or any staff?

2) **Tagged bot messages**
   - Always become candidate first?
   - Or: show a 1-tap “Confirm task draft” to the tagger, then create task?

3) **Recipient confirmation**
   - Does the person assigned a task need to “Accept” it? (adds friction)
   - Or no acceptance, just due-soon acknowledgement? (recommended default)

4) **Category → triager routing**
   - Confirm the initial mapping per category (GM vs Head Chef vs Finance contact).

5) **Low-confidence trend insights**
   - Always candidates (recommended), and how often surfaced (weekly/monthly).

---

*End of draft.*
