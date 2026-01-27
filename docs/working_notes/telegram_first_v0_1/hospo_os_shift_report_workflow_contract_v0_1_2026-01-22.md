# Shift Report Workflow Contract (v0.1) — Telegram-First (2026-01-22)

This document defines the **end-to-end workflow contract** for shift reports in Hospo‑OS v0.1, implementable without guessing.

It assumes:
- Telegram is the primary interaction UI (DM + site managers group).
- Shift report templates use **pre-built modules** with a **cap of 7** selected modules per wizard, plus required Follow-ups/Actions.
- Shift reports are due **by 02:00 next day** and prompt appears **45 minutes before scheduled end of service**.

---

## 1) Goals (what this workflow is for)

- Make shift report submission **fast** and usable for site teams.
- Store shift info **structured + searchable** (not lost in email/spreadsheets).
- Ensure **follow-ups/actions** in reports get captured as Action Hub candidates/tasks.
- This workflow is **not “compliance policing”**. Gentle nudges are allowed; human agency remains.

---

## 2) Key objects and identifiers

### 2.1 ShiftReportInstance
Represents the required report for a **site × service instance × date**.

Required fields:
- tenant_id
- site_id
- service_id (e.g., Lunch/Dinner or custom)
- service_date (local date)
- scheduled_end_time_local (HH:MM)
- prompt_at_local = scheduled_end_time_local - 45m
- hard_deadline_local = 02:00 next day
- template_mode: {single, split}
- module_set_single[] or module_set_foh[] and module_set_boh[]
- status (see state machine)
- pinned_message_id (optional; if pinning used)
- claim_records[] (who claimed what, when)

### 2.2 ShiftReportSection
A section contribution (FOH/BOH/SINGLE) for that instance.

Fields:
- instance_id
- section_type: {single, foh, boh}
- author_user_id
- started_at
- submitted_at
- content_structured (module responses)
- content_narrative (final text)
- attachments[] (optional)
- audio_refs[] (optional)
- transcript (optional, if voice used)
- followups_text (required module, may be “None”)
- followups_items[] (optional parsed bullets)

### 2.3 ShiftReportFinal
The “finalised snapshot” used for morning consumption:
- instance_id
- finalised_at
- included_sections: {foh_done?, boh_done?, single_done?}
- missing_sections[] (if any)
- is_late: boolean (finalised after hard deadline)
- version_id (if you version the final snapshot; recommended)

---

## 3) State machine (ShiftReportInstance)

States:
- SCHEDULED (instance created)
- PROMPTED (prompt posted)
- CLAIMED (at least one claim recorded)
- IN_PROGRESS (at least one section wizard started)
- PARTIALLY_SUBMITTED (some section submitted; others pending)
- SUBMITTED (all required sections submitted OR single submitted)
- AUTO_FINALISED (final snapshot created at 02:00; may have missing sections)
- LATE_SUBMITTED (a missing section submitted after 02:00; becomes addendum/version)
- MISSED (02:00 passed and no sections submitted) — still allows late submission but flagged

Allowed transitions:
- SCHEDULED → PROMPTED at prompt_at
- PROMPTED → CLAIMED when a user claims any section/full
- CLAIMED → IN_PROGRESS when first wizard response received
- IN_PROGRESS → PARTIALLY_SUBMITTED when first section submits
- PARTIALLY_SUBMITTED → SUBMITTED when remaining required sections submit
- PROMPTED/CLAIMED/IN_PROGRESS/PARTIALLY_SUBMITTED/SUBMITTED → AUTO_FINALISED at 02:00 (create final snapshot)
- AUTO_FINALISED → LATE_SUBMITTED when a missing section arrives after 02:00
- PROMPTED/CLAIMED/IN_PROGRESS/PARTIALLY_SUBMITTED → MISSED at 02:00 if nothing submitted at all

Notes:
- “SUBMITTED” means all sections required by template_mode have been submitted by users *before* 02:00.
- Auto-finalisation at 02:00 always occurs (creates a final snapshot of what exists), regardless of SUBMITTED vs partial.

---

## 4) Prompt timing and visibility (group pin lifecycle)

### 4.1 When the prompt appears
At prompt_at_local (scheduled_end - 45m), bot posts to **site managers group**:

Message: “{Service} shift report due for {Site}. Choose how you’re completing it.”

Buttons (template_mode dependent):
- If single mode: “I’ll do full report”, “Assign…”
- If split mode: “FOH section”, “BOH section”, “Full report”, “Assign…”

### 4.2 Pinning behaviour (optional but recommended)
- Bot pins the prompt message and keeps it pinned **until final snapshot created** and (optionally) until missing sections are completed.
- The pinned message is **edited** to show current status:
  - FOH: not started / in progress / done (if split)
  - BOH: not started / in progress / done (if split)
  - Claimed by: {user} (per section)
  - Deadline: 02:00
  - Buttons: “Open FOH”, “Open BOH”, “Open full”, “Reassign”, “Nudge”

### 4.3 “Claimed but not started” is OK
- Claiming indicates intent and visibility; it does not require immediate start.
- No frequent “are you doing it?” nudges.
- Gentle escalation at key times only (see section 7).

---

## 5) Claiming rules (avoid accidental claims)

### 5.1 Confirmation step in DM
When a user presses a claim button, bot opens DM:

“Confirm: you are completing {Site} {Service} shift report ({FOH/BOH/full}) for {date}.”

Buttons: Confirm / Cancel

Only on Confirm does the system record the claim and update pinned status.

### 5.2 Takeover / reassign
If a section is already claimed and another user presses the claim button:
- Bot responds: “Already claimed by {user}. Take over?”
Buttons: Take over / Cancel

Takeover creates an audit event.

---

## 6) DM wizard execution (voice-first but safe)

### 6.1 Module sequence
The wizard runs through selected modules (up to 7), in configured order, then runs **Follow-ups/Actions (M0)** last.

### 6.2 Voice vs text
- Voice is allowed only inside explicit “voice flows” (this wizard).
- If STT system is unavailable, bot shows:
  **“Voice transcription is currently unavailable. Please type your responses.”**
- When STT is unavailable, the wizard switches to **text-only mode for the remainder** of that section/report to avoid repeated paid failures.

### 6.3 Async UX (latency masking)
After each voice note:
- bot acknowledges immediately (“Got it. Next module…”) and continues.
- transcription happens asynchronously; final draft appears after wizard completion.

### 6.4 Draft confirmation
When all modules are answered:
- bot posts a “Draft ready” message in DM with:
  - formatted section text
  - structured highlights
  - Follow-ups/Actions preview
Buttons:
- Submit section
- Edit (text)
- Cancel (save as draft; optional)

### 6.5 Section submission
On “Submit section”:
- Section is marked submitted with timestamp.
- Pinned status updates accordingly.
- If split mode: instance becomes PARTIALLY_SUBMITTED until both FOH and BOH are submitted.

---

## 7) Escalation policy (gentle, not policing)

The goal is visibility, not harassment.

Default escalation checkpoints (configurable later):
- At scheduled_end_time: if unclaimed, edit pinned status (“still unclaimed”).
- At scheduled_end + 30m: DM the site report pool with one-tap “Claim” buttons.
- At scheduled_end + 90m: DM GM/AGM: “Report still not started/submitted — assign or take over.”
- At 01:30: final DM reminder to claimant(s) or GM if unclaimed.
- At 02:00: auto-finalise snapshot and flag any missing sections.

No more than one message per checkpoint per user (rate-limited).

---

## 8) Auto-finalisation at 02:00

At 02:00 local time:
- System creates ShiftReportFinal snapshot including any submitted sections.
- If FOH submitted but BOH missing (split mode):
  - Final snapshot includes FOH and marks BOH missing.
- If nothing submitted:
  - Final snapshot marks report as MISSED.

Late submissions after 02:00:
- accepted and recorded as LATE_SUBMITTED addendum/version.
- visible next morning with “late” flag.

---

## 9) Action candidate creation (nightly)

### 9.1 Default rule (low noise)
Nightly candidate extraction reads **Follow-ups/Actions (M0)** only:
- If Follow-ups is “None”, create no candidates.
- If Follow-ups has bullets, LLM drafts TaskCandidates:
  - title, category, suggested due date (only if explicit), evidence quotes
  - confidence per field
- Candidates are not tasks until triaged/approved by Action Hub workflow.

### 9.2 Weekly/monthly insights (optional later)
- Weekly/monthly scans can analyse whole reports for recurring issues and output “Insight candidates” (not tasks) for review.

---

## 10) Data outputs and tagging (for search + trend later)

At minimum, deterministic tags captured per instance/section:
- site_id, service_id, date, day_of_week
- template_mode, modules_enabled
- submission_status (submitted/partial/missed/late)
- author_user_id per section
- presence flags: staffing_issue?, maintenance_issue?, supplier_issue?, vip_present? (based on module responses)
Optional:
- controlled LLM tags per module (only if budgeted), stored with confidence.

---

## 11) Failure handling (expected and acceptable)

- If a section cannot be transcribed, switch to text-only mode and proceed.
- If OpenTable/Toast prefills are unavailable, wizard still proceeds; prefill fields marked “unavailable”.
- If bot lacks pin permissions, proceed without pinning; rely on group post + DM reminders.

---

## 12) Open items (not yet locked)
- Exact composition of the “site report pool” for DM escalations.
- Whether “Submit section” should be required, or section auto-submits on wizard completion (not recommended v0.1).
- Whether to keep pinned message after 02:00 until late submission, or unpin at 02:00.

---

*End of contract.*
