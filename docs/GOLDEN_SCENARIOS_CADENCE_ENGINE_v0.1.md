# Golden Scenarios — Cadence Engine v0.1

This document is a **human-readable** set of end-to-end scenarios used as acceptance references for v0.1 pilots.
Cadence Engine covers:
- weekly forecasting (mobile-first web UI launched from Telegram),
- per-service shift reports (Telegram-first, voice supported),
- weekly review (Telegram-first).

> Deterministic-first: numbers are computed in SQL; LLM is optional for summaries only.

---

## GS-CE-01 — Normal dinner shift report (single author, voice answers)

**Setup**
- Site has dinner service window ending 22:00.
- `prompt_offset_mins=45`, deadline `02:00`.
- Template has 4 modules: Service Overview, Ops Issues, BOH Quality, Follow Ups / Actions.

**Flow**
1. 21:15: Bot posts claim prompt in site managers group.
2. GM presses **“I’ll do it”**.
3. Bot DMs GM and starts questions:
   - GM replies via voice for narrative modules (Service Overview, Ops Issues, BOH Quality).
   - Bot immediately moves on to next question while transcribing in background.
   - GM types follow-up bullets in Follow Ups / Actions.
4. Bot shows a formatted draft in DM and asks **Confirm Submit**.
5. GM confirms.
6. System stores structured shift report record + evidence bundle.
7. System emits `shift_report.submitted` event containing follow-up bullets.
8. Action Hub creates Task Candidates (capped) and routes to triage buckets.

**Acceptance**
- GM finishes without waiting for transcription after each voice note.
- If a voice note fails to transcribe, bot requires typed response for that module.
- Follow-ups become candidates only (not auto tasks).

---

## GS-CE-02 — Chaotic Friday dinner (busy group chat, pinned prompt)

**Setup**
- `prompt_pin_enabled=true` and bot has permission.

**Flow**
1. Bot posts claim prompt in a noisy group chat.
2. Bot pins the prompt so it stays visible.
3. Head Chef claims BOH section (split mode) while GM claims FOH section.
4. Each completes their section in DM.
5. Bot unpins prompt after both sections are submitted (or at deadline).

**Acceptance**
- Prompt remains accessible even if buried by chatter.
- Pin/unpin only occurs if bot has permission; otherwise falls back to DM reminders.

---

## GS-CE-03 — FOH completed, BOH missing: partial finalisation at deadline

**Setup**
- Split mode enabled.
- FOH completed, BOH not completed by 02:00.

**Flow**
1. FOH section submitted successfully.
2. BOH section never submitted.
3. At 02:00 deadline scan, report is finalised as **partial**.
4. GM receives DM noting missing BOH section.
5. Completion metrics log that BOH section was consistently missed (for later trend surfacing).

**Acceptance**
- No “blank submission” is allowed; missing section is explicitly flagged.
- The system does not endlessly nag; one deadline notice is sufficient by default.

---

## GS-CE-04 — Weekly forecast on Thursday with booking pace visualisation + approval

**Setup**
- Forecast prompt scheduled Thu 09:00.
- Booking pace snapshots exist for at least `min_history_weeks`.
- Approval is enabled; approver role = Owner.

**Flow**
1. Thu 09:00: Bot DMs GM: “Forecast window open” with link to forecast grid.
2. Forecast page loads:
   - last 8 comparable services,
   - last forecast variance,
   - bookings now + expected final bookings (pace curve).
3. System proposes a starting forecast (covers×SPH).
4. GM edits a few days and submits.
5. Owner receives DM with Approve/Reject buttons.
6. Owner rejects with comment.
7. GM revises and resubmits as a new version; owner approves.

**Acceptance**
- Every submission creates an immutable version.
- Reject requires comment.
- System never changes forecast numbers automatically after submission.

---

## GS-CE-05 — Weekly review Monday morning with follow-ups

**Setup**
- Weekly review prompt scheduled Mon 09:00.
- Review modules include Follow Ups / Actions (mandatory).

**Flow**
1. Bot DMs GM snapshot metrics and prompts for commentary.
2. GM types quick notes and action bullets.
3. On submit, system stores review and emits follow-ups to Action Hub.

**Acceptance**
- Snapshot includes data coverage flags (e.g., labour not final).
- Follow-ups become candidates and route to correct triage buckets.

