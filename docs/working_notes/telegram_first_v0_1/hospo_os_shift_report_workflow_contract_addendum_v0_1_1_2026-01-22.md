# Shift Report Workflow — Chaotic Nights Addendum (v0.1.1 draft, 2026-01-22)

This addendum stress-tests the **Shift Report Workflow Contract (v0.1)** against “chaotic night” scenarios 1–3 and records the resulting workflow refinements.

Principle reminder: **Cadence is not compliance policing.** The product reduces friction, stores structured operational memory, and captures follow-ups as actions. Gentle reminders are acceptable; staff agency remains.

---

## Scenario 1 — Nobody claims

### What happens (minimal spam, high visibility)
1) **45 mins before scheduled end**: bot posts + pins the “Shift report due” card in the site managers group.
2) **At scheduled end**: bot *edits the pinned card* to show “Still unclaimed”.
3) **+30 mins**: bot DMs the configured “report pool” (e.g., GM/AGM/FOH lead/Head Chef) with one-tap claim buttons.
4) **+90 mins**: bot DMs GM/AGM: “Report still unclaimed — assign or take over.”
5) **01:30**: final DM reminder to GM/AGM (and/or pool).
6) **02:00**: auto-finalise snapshot:
   - If nothing submitted → status = **MISSED**, with “No sections submitted” evidence.

### Refinement from stress test
- Prefer **editing the pinned message** over posting repeated group messages.
- Group posts beyond the initial pinned prompt should be **optional** and rate-limited.

---

## Scenario 2 — Claimed early, then completed later

### Realistic behaviour
Someone claims early to signal accountability, then actually fills it in later (e.g., on the journey home).

### Workflow refinement
- Split “Claimed” vs “In progress”:
  - **CLAIMED** = intent recorded (no need to start immediately)
  - **IN_PROGRESS** = wizard started (first response captured)
- Do **not** nag frequently (no 10-minute nudges).

### Pinned card should reflect this clearly
- “Claimed by Alex (not started yet)” is visible, so:
  - others don’t assume it’s done
  - takeover is available if needed

---

## Scenario 3 — Claimed, but claimant disappears

### Problem
Claiming can block social accountability if others assume it’s handled, but claimant becomes unavailable.

### Refinements
1) **Claim does not lock the report.**  
   - “Take over” is always available from the pinned card and from DM prompts.
2) **Takeover flow**
   - If someone presses “Take over”, the bot records takeover and optionally notifies original claimant.
3) **Draft autosave**
   - Any partial wizard progress is autosaved after each module response.
   - On takeover, new claimant chooses:
     - “Continue from draft” (recommended)
     - “Start fresh”
4) **02:00 behaviour**
   - If drafts exist but nothing formally submitted:
     - mark MISSED for deadline purposes
     - preserve the draft for late completion the next morning
     - show “Draft exists” indicator in oversight views (not a leadership broadcast)

---

## Cross-scenario refinements to the v0.1 contract

### A) Pinned prompt status model (more explicit)
Pinned card should display per section (single or split):
- Unclaimed
- Claimed (not started)
- In progress
- Submitted
- Missing (at 02:00)

Also include:
- last activity time (e.g., “last action 23:10”)
- deadline (02:00)
- buttons: Claim / Open wizard / Take over / Reassign

### B) Escalation remains gentle
The escalation ladder remains as defined (scheduled end, +30m, +90m, 01:30, 02:00), but:
- rely on **DM to pool/GM** instead of noisy group chatter
- edits to pinned message provide passive visibility

### C) “Emergency text mode” optional safety valve
If the report is still not submitted close to 02:00, offer the claimant/GM:
- “Quick text mode: type 3 bullets (what happened / issues / actions)”
This does not replace the structured modules, but prevents a total miss.

### D) Accountability metrics (for operational improvement, not policing)
Track deterministically per user/role:
- section completion rate (FOH/BOH)
- average completion time
- missed-at-deadline count
Surface as internal ops insight (GM/Ops Director), not public shaming.

---

## Recommended updates to the main contract document
These refinements should be merged into the next version of the contract as:
- Clarified “Claimed vs In Progress” semantics
- Always-available takeover
- Draft autosave + takeover “continue draft” option
- Pinned card enhanced state display
- Optional emergency text mode near deadline

---

*End of addendum.*
