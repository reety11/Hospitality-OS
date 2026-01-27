# Hospo-OS System Contracts — v0.1.1 (Telegram-first)
**Date:** 2026-01-27  
**Status:** Canonical for v0.1 pilots

This document defines **how agents communicate** and how operator-facing actions are approved.

> Errata: Some earlier drafts referenced `shift_report.followups`. The canonical Cadence→Action Hub event name in v0.1 is **`shift_report.submitted`** (see `docs/event_taxonomy.md`).

---

## 1) Message envelope
All cross-agent requests/responses use a common envelope:

```json
{
  "message_id": "uuid",
  "timestamp": "RFC3339",
  "tenant_id": "string",
  "site_id": "string|null",
  "from_agent": "cadence_engine",
  "to_agent": "action_hub",
  "type": "event",
  "name": "shift_report.submitted",
  "payload": {},
  "evidence": []
}
```

Notes:
- For v0.1 pilots (D-050), any reference to “WhatsApp” as operator messaging should be read as **Telegram**.
- Deterministic-first: payloads are structured; LLM use is schema-guarded.

---

## 2) Approval + audit invariants
- Any state-changing user action must be logged to `audit_log`.
- “Create task” always stores evidence_bundle links and traceability to source items (shift_report_id, alert_id, message_id, etc.).

---
