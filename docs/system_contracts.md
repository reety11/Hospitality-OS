# Hospo-OS System Contracts

This document defines **how agents communicate** and how operator-facing actions are approved.

## 1) Message envelope

All cross-agent requests/responses use a common envelope:

```json
{
  "message_id": "uuid",
  "timestamp": "RFC3339",
  "tenant_id": "string",
  "site_id": "string|null",
  "from_agent": "service_sentinel",
  "to_agent": "labour_optimizer",
  "type": "request|response|event",
  "name": "capacity_stress_score",
  "payload": {},
  "evidence": [
    {"kind": "bq_query", "ref": "jobs/<id>", "summary": "short"},
    {"kind": "gcs_object", "ref": "gs://.../invoices/...", "summary": "invoice pdf"}
  ]
}
```

## 2) Insight object (what gets shown to operators)

```json
{
  "insight_id": "uuid",
  "tenant_id": "string",
  "site_id": "string|null",
  "severity": "info|low|medium|high|critical",
  "category": "service|reservations|margin|labour|finance|overheads|marketing|facilities|compliance",
  "headline": "short operator-friendly sentence",
  "impact": {"currency": "GBP", "estimated_value": 0, "unit": "per_week|per_month|one_off"},
  "confidence": 0.0,
  "recommended_actions": [
    {"action_id": "uuid", "label": "human readable", "requires_approval": true}
  ],
  "evidence_links": [{"label": "Invoice PDF", "url": "signed_url"}]
}
```

## 3) Approval workflow

**Default policy:** actions are *recommended*; execution requires approval in the web dashboard.

- WhatsApp is used to **notify** and deep-link to an approval screen.
- Approver roles: Owner, GM, Head Chef, Exec Chef.
- Each action is tagged with `required_role` and `risk_level`.

## 4) Core request types (v1)

- `service.capacity_stress_score`
- `reservations.safe_squeeze_plan`
- `prep.forecast_to_prep_plan`
- `finance.invoice_lookup`
- `finance.overhead_outliers`
- `labour.rota_recommendations`
- `marketing.offpeak_fill_plan`
- `facilities.energy_anomaly_check`
- `compliance.exception_audit_pack`

## 5) Guardrails

- No agent may directly modify another agent's internal tables.
- No customer/guest messaging may be sent without explicit approval in v1.
- No accounting re-coding may be posted to Xero without approval.
- No availability changes on third-party reservation channels without approval.



---

## Additions (2026-01-26) — Telegram-first pilot note

For v0.1 pilots (D-050), any reference in this document to "WhatsApp" as the operator messaging channel should be read as **"Telegram"** unless explicitly stated otherwise. The contract remains unchanged:

- Humans stay in the loop (approval gates where required).
- Deterministic calculations first; LLM only under strict schemas.
- All tasks and approvals are stored in the Hospo-OS data model; messaging is a UI/transport.


---

## Additions (2026-01-26) — Cadence → Action Hub follow-ups envelope

Cadence Engine produces “Follow Ups / Actions” in shift reports and weekly reviews. These must flow into Action Hub as **Task Candidates** (not automatic tasks by default).

### Contract: `ShiftReportFollowupsEnvelope` (v0.1)

This contract is carried inside the standard system message envelope (`type: "event"`), or can be persisted into a shared intake table read by Action Hub.

```json
{
  "message_id": "uuid",
  "timestamp": "RFC3339",
  "tenant_id": "string",
  "site_id": "string",
  "from_agent": "cadence_engine",
  "to_agent": "action_hub",
  "type": "event",
  "name": "shift_report.followups",
  "payload": {
    "source_type": "shift_report | weekly_review",
    "source_id": "string",
    "site_id": "string",
    "period": {
      "service_date": "YYYY-MM-DD | null",
      "service_name": "lunch|dinner|null",
      "week_start_date": "YYYY-MM-DD | null"
    },
    "followups": [
      {
        "bullet_id": "string",
        "bullet_text": "string",
        "entered_by_user_id": "string|null",
        "section_type": "single|foh|boh|null",
        "created_at": "RFC3339"
      }
    ],
    "context": {
      "report_summary": "string (optional; deterministic or LLM summary)",
      "report_bq_ref": "bq://<dataset>.<table>/<id>",
      "raw_gcs_refs": ["gs://... (optional)"]
    }
  },
  "evidence": [
    {"kind": "bq_row", "ref": "cadence_shift_reports:<shift_report_id>", "summary": "Shift report record"},
    {"kind": "gcs_object", "ref": "gs://.../raw/telegram/... (optional)", "summary": "Raw source messages"}
  ]
}
```

**Rules:**
- Cadence Engine must not create tasks directly from narrative sections. It only emits follow-ups from the explicit module.
- Action Hub runs LLM parsing on `bullet_text` to infer owner, due date, and category; this step is threshold-gated and auditable.
- Candidate caps and overflow policies are owned by Action Hub config (see Action Hub PRD v0.2 and decisions D-052/D-053).

---

## Additions (2026-01-26) — Org Memory query/answer envelope (Telegram-first)

Org Memory handles operator questions and returns evidence-grounded answers. For cross-agent use (optional), these can be represented as system messages.

### Contract: `OrgMemoryQueryEnvelope` (v0.1)

```json
{
  "message_id": "uuid",
  "timestamp": "RFC3339",
  "tenant_id": "string",
  "site_id": "string|null",
  "from_agent": "telegram_bot",
  "to_agent": "org_memory",
  "type": "event",
  "name": "org_memory.query",
  "payload": {
    "query_id": "uuid",
    "asked_by_user_id": "string",
    "channel": "telegram_dm|dashboard",
    "query_text": "string",
    "filters": {
      "source_types": ["uploaded_doc","shift_report","weekly_review","task"],
      "site_id": "string|null",
      "date_from": "YYYY-MM-DD|null",
      "date_to": "YYYY-MM-DD|null"
    }
  },
  "evidence": [
    {"kind": "gcs_object", "ref": "gs://.../raw/telegram/...", "summary": "Raw telegram update (optional)"}
  ]
}
```

### Contract: `OrgMemoryAnswerEnvelope` (v0.1)

```json
{
  "message_id": "uuid",
  "timestamp": "RFC3339",
  "tenant_id": "string",
  "site_id": "string|null",
  "from_agent": "org_memory",
  "to_agent": "telegram_bot",
  "type": "response",
  "name": "org_memory.answer",
  "payload": {
    "answer_id": "uuid",
    "query_id": "uuid",
    "answer_markdown": "string",
    "confidence": 0.0,
    "citations": [
      {
        "source_type": "uploaded_doc|shift_report|weekly_review|task",
        "source_id": "string",
        "chunk_id": "string",
        "title": "string",
        "excerpt": "string"
      }
    ],
    "no_evidence": false
  },
  "evidence": [
    {"kind": "bq_rows", "ref": "org_memory_retrievals:<query_id>", "summary": "Vector search results"},
    {"kind": "bq_rows", "ref": "org_memory_answers:<answer_id>", "summary": "Answer log record"}
  ]
}
```

**Rules:**
- Org Memory must never generate an answer without citations in evidence-only mode (default).
- RBAC and site scoping must be enforced before any citation is returned.

### Handoff: `OrgMemoryCreateTaskDraft` (to Action Hub)

If a user taps “Create task from answer”, Org Memory sends a draft request to Action Hub with citations as evidence. Action Hub must DM-confirm before creating the task (default).

```json
{
  "message_id": "uuid",
  "timestamp": "RFC3339",
  "tenant_id": "string",
  "site_id": "string|null",
  "from_agent": "org_memory",
  "to_agent": "action_hub",
  "type": "request",
  "name": "task_draft_from_memory_answer",
  "payload": {
    "answer_id": "uuid",
    "query_text": "string",
    "suggested_task_title": "string",
    "suggested_task_body": "string",
    "suggested_due_date": "YYYY-MM-DD|null",
    "citations": [ /* same structure as above */ ]
  },
  "evidence": [
    {"kind": "bq_rows", "ref": "org_memory_answers:<answer_id>", "summary": "Answer and citations"},
    {"kind": "gcs_object", "ref": "gs://... (optional)", "summary": "Linked SOP PDF / raw context"}
  ]
}
```

---

## Additions (2026-01-27) — Build-breaker contracts (Telegram limits, schema repair, media persistence, quiet hours)

### Telegram message construction contract (hard limit handling)
All outbound Telegram messages **must** be created via a shared message builder that:
- enforces Telegram platform limits (e.g. ~4096 characters per message),
- supports deterministic pagination (editable message + next/prev buttons),
- preserves Markdown escaping safely,
- never crashes the agent due to oversize content.

**Contract:** If content exceeds limits, the builder must either:
1) paginate into multiple pages, or
2) truncate safely and provide a “view more” link (dashboard), depending on context.

### LLM schema-validation + repair loop contract
For any LLM output that must conform to a JSON schema:
1) validate deterministically (schema validation),
2) if invalid, run a bounded repair loop:
   - feed the validation error + original JSON back to the LLM,
   - retry up to `tenant_config.llm_runtime.max_json_repair_attempts`,
3) if still invalid, fall back to:
   - a human confirm/edit flow, or
   - deterministic minimal record creation when safe (never fabricate fields).

All attempts are logged to cost metering and audit logs.

### Telegram media persistence contract (voice notes + attachments)
Telegram media links are not reliable for later use (can expire/require auth).
**Contract:**
- immediately download binary media using Telegram file APIs,
- store to GCS (raw zone) with immutable object name,
- persist only the GCS URI in records,
- generate signed URLs on-demand for dashboard access using TTL from `tenant_config.storage_security.signed_url_ttl_seconds`.

### Quiet hours enforcement contract
All non-workflow-scheduled outbound notifications must pass through a deterministic notifier that:
- computes effective quiet hours (tenant + optional site override),
- queues non-bypass severities,
- delivers queued items at the configured digest/send time,
- records delivery attempts and outcomes.

Cadence shift-report prompts are considered workflow-scheduled and are governed by Cadence Engine timing unless explicitly configured.

### Data freshness (“as of”) contract
Any metric output presented to users (Telegram or dashboard) must include:
- `Data updated as of: <timestamp>` (and optionally local time),
- a statement when freshness is unknown,
- no claims of real-time precision when upstream sync is delayed.


---

## Addendum 2026-01-27 — Telegram outbound rendering safety
- All outbound Telegram messages MUST be produced by a shared `TelegramMessageBuilder` that:
  - enforces Telegram size limits (e.g., 4096 chars),
  - paginates deterministically for lists/digests,
  - escapes/validates Telegram MarkdownV2 (or selected parse mode),
  - degrades gracefully (truncate + link) rather than failing.


## Addendum 2026-01-27 — Draft TTL and idempotent ingest
- Webhook ingest is at-least-once; handlers must be idempotent on `telegram_update_id` and callback ids.
- Pending-confirm drafts must expire automatically after configured TTL (default 24h).


---

## v0.1.1 system contracts
Canonical for Telegram-first v0.1 pilots:
- `docs/system_contracts_v0.1.1.md`

Errata: use `shift_report.submitted` as the canonical event name (not `shift_report.followups`).
