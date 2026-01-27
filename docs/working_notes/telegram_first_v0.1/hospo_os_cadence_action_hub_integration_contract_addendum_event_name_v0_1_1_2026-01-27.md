# Cadence ↔ Action Hub Integration Contract Addendum — Canonical Event Name (v0.1.1)
**Date:** 2026-01-27  
**Status:** Working addendum (drift-proofing)

To prevent contract drift, the canonical event name for Cadence → Action Hub in v0.1 is:

- **Event name:** `shift_report.submitted`

Cadence emits `shift_report.submitted` after a ShiftReportInstance is persisted.
Action Hub consumes `shift_report.submitted` and creates TaskCandidates from the Follow-ups/Actions module (per integration contract).

Any mention of `shift_report.followups` in older drafts is deprecated.
