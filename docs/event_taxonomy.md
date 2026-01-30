# Hospo-OS Event Taxonomy
This file defines the canonical event types used for deterministic orchestration (Pub/Sub + Workflows + Scheduler).

## Event envelope
All events MUST follow this envelope:

```json
{
  "event_id": "uuid",
  "event_type": "domain.action",
  "occurred_at": "RFC3339",
  "received_at": "RFC3339",
  "tenant_id": "string",
  "site_id": "string|null",
  "source_system": "string",
  "source_record_id": "string|null",
  "correlation_id": "string|null",
  "idempotency_key": "string",
  "payload": { }
}
```

## Standard event types
- `invoice.received` (finance): Inbound provider received message with one or more invoice attachments; raw files stored to GCS.
- `invoice.processed` (finance): Invoice successfully extracted and normalised into BigQuery.
- `ledger.snapshot.ready` (finance): Accounting ledger snapshot imported (e.g., Xero GL extract).
- `vat.period.updated` (finance): VAT period config or snapshot updated for a tenant/entity.
- `stocktake.completed` (inventory): A stocktake has been completed and posted in inventory system.
- `purchase.order.received` (inventory): Purchase order or delivery note imported.
- `recipe.updated` (inventory): Recipe/BOM changed in inventory system.
- `supplier.price.updated` (inventory): Supplier item price changed materially (or detected from invoices).
- `pos.check.closed` (pos): A check/bill is closed in POS.
- `pos.item.voided` (pos): Item void/comp recorded (with reason if available).
- `kds.backlog.changed` (service): Kitchen backlog/ticket-time proxy updated (from KDS if integrated).
- `reservation.created` (reservations): New reservation created.
- `reservation.updated` (reservations): Reservation modified (party size/time/notes).
- `reservation.cancelled` (reservations): Reservation cancelled.
- `table.status.changed` (service): Table status changed (seated/ordered/mains/dessert/paid).
- `rota.published` (labour): Schedule published in rota tool.
- `timeclock.shift.closed` (labour): Shift clock-out recorded.
- `campaign.sent` (marketing): A marketing campaign was sent (email/SMS).
- `direct_booking.share.changed` (marketing): Direct vs aggregator booking share changed materially.
- `haccp.check.submitted` (compliance): HACCP checklist submitted (with optional photos).
- `temperature.reading.recorded` (compliance): Temperature reading recorded (manual or IoT).
- `energy.meter.reading.ingested` (facilities): Smart meter interval data ingested.
- `utility.bill.ingested` (facilities): Utility bill ingested (PDF or structured).

## Scheduled jobs
- `daily.flash.finance` (Europe/London): `0 7 * * *` — Daily finance flash (controller).
- `weekly.pack.finance` (Europe/London): `0 7 * * MON` — Weekly controller pack + overhead watchlist.
- `weekly.pack.margin` (Europe/London): `0 8 * * MON` — Weekly margin pack; deeper analysis if recent stocktake.
- `daily.ops.digest` (Europe/London): `0 10 * * *` — Daily ops digest (non-urgent insights).
- `month_end.close` (Europe/London): `0 8 1 * *` — Month-end rollups and executive pack.
- `vat.reminders` (Europe/London): `0 9 * * *` — VAT due-date reminder checks.

## Notes
- Events should be idempotent. Consumers must dedupe using idempotency_key.
- Workflows should write agent run records and Insight/Task outputs per system_contracts.md.
---

## Additions (2026-01-12) — Virtual Controller v0.1 events

The following event types are added/clarified for Virtual Controller v0.1:

- `supplier_statement.processed` (finance): A supplier statement (monthly account statement) has been classified and parsed to extract referenced invoice list into BigQuery. **Statements are not spend**.
- `data_quality.invoice_coverage.low` (data_quality): Signal that invoice coverage for a site/supplier is incomplete or degraded (e.g., expected cadence missed). Downstream agents should reduce confidence and annotate outputs accordingly.
- `grn.discrepancy.detected` (inventory): Goods Received discrepancy detected (received qty differs from PO qty). Used to trigger under-delivery/credit recovery tasks.

---

## Additions (2026-01-16) — Action Hub v0.1 events and schedules

The following event types are added for Action Hub v0.1:

- `whatsapp.message.received` (messaging): Inbound WhatsApp message received via provider webhook (e.g., Twilio), persisted to raw storage and normalised to BigQuery.
- `task_candidate.created` (ops): A Task Candidate was created (triage queue item) from a low-signal source (e.g., ambient WhatsApp).

The following scheduled jobs are added for Action Hub v0.1:

- `weekly.pack.action_hub` (Europe/London): `0 9 * * MON` — Weekly Action Hub digest and triage reminders (bundled).
- `daily.action_hub.sla_scan` (Europe/London): `15 9 * * *` — Daily SLA scan: due-soon/overdue detection, acknowledgement gates, escalation decisions (service-window aware).

Notes:
- If events are not yet wired for tasks/candidates, Action Hub may run purely schedule-driven and treat BigQuery tables as the source of truth.
- In all cases, consumers must be idempotent (dedupe by idempotency_key).


---

## Additions (2026-01-27) — Action Hub v0.2.2 schedules

The following scheduled jobs are added for pending draft expiry:

- `hourly.action_hub.draft_expiry` (Europe/London): `0 * * * *` — Hourly sweep to expire pending-confirm drafts past TTL.


---

## Additions (2026-01-26) — Telegram-first Action Hub v0.2 events

The following event types are added/clarified for Telegram-first pilots (D-050) and Action Hub v0.2:

- `telegram.message.received` (messaging): Inbound Telegram update containing a message; persisted to raw storage and normalised to BigQuery (`ah_source_messages`).
- `telegram.callback.received` (messaging): Inbound Telegram callback query from an inline button (pagination, confirm/create, task updates).
- `email.action_forward.received` (messaging): Email forwarded into the Action Hub capture inbox (Option B first-line comment), persisted to raw storage and normalised for draft creation.
- `shift_report.submitted` (cadence): A shift report was submitted (structured payload). Action Hub consumes this to create **Task Candidates** from the Follow Ups / Actions section (capped; overflow supported).

Notes:
- These events are compatible with schedule-driven operation: if Pub/Sub wiring is not yet present, Action Hub may poll the relevant tables and emit internal run records.


---

## Additions (2026-01-26) — Cadence Engine events

### Cadence events (additional)

- `shift_report.prompted` — claim prompt posted for a service (may be pinned).
- `shift_report.claimed` — a user claimed responsibility for a shift report (single or FOH/BOH section).
- `shift_report.section.submitted` — one section (FOH/BOH) submitted (split mode).
- `shift_report.finalised` — report finalised (full or partial) at submission or deadline.
- `forecast.prompted` — weekly forecast window opened/prompted.
- `forecast.submitted` — a forecast version was submitted.
- `forecast.approved` — forecast version approved.
- `forecast.rejected` — forecast version rejected with comments.
- `weekly_review.prompted` — weekly review prompt sent.
- `weekly_review.submitted` — weekly review version submitted.
- `cadence.booking_snapshot.created` — booking pace snapshot stored (daily).

---

## Additions (2026-01-26) — Organisational Memory events

The following event types are added for Organisational Memory (`org_memory`) v0.1:

- `org_memory.document_uploaded` (memory): A knowledge document was uploaded (raw file stored) and ingestion has been requested.
- `org_memory.document_ingested` (memory): Document ingestion completed successfully; chunks and embeddings are available for retrieval.
- `org_memory.document_ingestion_failed` (memory): Document ingestion failed (parse/extract/embed); includes failure_reason.
- `org_memory.index_refresh.completed` (memory): Incremental indexing refresh finished (counts + cap stops).
- `org_memory.query_received` (memory): A user query was received (Telegram DM or dashboard search).
- `org_memory.answer_generated` (memory): An answer was returned (retrieval-only or LLM-generated) with citations.
- `org_memory.knowledge_gap_created` (memory): A knowledge gap was logged and handed off to Action Hub as a candidate/task.

The following scheduled jobs are added:

- `daily.org_memory.index_refresh` (Europe/London): `30 4 * * *` — Daily incremental index refresh for operational sources and any missed events.
- `daily.org_memory.cost_scan` (Europe/London): `45 4 * * *` — Daily cost/cap scan and usage rollups.

---

## Additions (2026-01-27) — Onboarding identity + notification delivery events

### Onboarding identity events
- `onboarding.invite.created` — An admin created a staff invite token (deep link).
- `onboarding.invite.claimed` — A staff user claimed an invite token and was bound to a Hospo-OS user record.
- `onboarding.invite.revoked` — An unclaimed invite token was revoked.
- `security.telegram_user.deactivated` — A bound Telegram user was deactivated (no longer eligible for assignments/notifications).

### Notification delivery events
- `notification.queued` — A notification was queued (e.g., due to quiet hours).
- `notification.delivered` — A notification was delivered successfully to a channel.
- `notification.suppressed` — A notification was suppressed/dropped (policy).


---

## Addendum 2026-01-27 — Alerts Inbox events
- `alert.created` — alert record persisted (agent output)
- `alert.opened` — user opened an alert detail (NEW→READ)
- `alert.snoozed` — user snoozed alert
- `alert.dismissed` — user dismissed alert (with reason)
- `alert.assigned` — user assigned alert to another user
- `alert.task_created` — task created from alert (stores alert_id link)
- `alert.reminder.sent` — unread reminder DM sent
- `task.status.undone` — user used Undo to reopen a recently completed task
 or revert a recently dismissed alert.

---

## Additions (2026-01-30) — Onboarding operational events

- `telegram.group.bound` (onboarding): A Telegram group was bound to a site and group_type for onboarding workflows.
- `connector.auth.succeeded` (onboarding): Connector credentials validated and stored (secret ref persisted).
- `connector.auth.failed` (onboarding): Connector auth failed (includes failure_reason).
- `connector.backfill.completed` (onboarding): Connector backfill run completed for a window (counts + watermark).
- `onboarding.mapping.decision_recorded` (onboarding): Provider mapping/normalisation decision recorded with evidence.
- `onboarding.gate.passed` (onboarding): Cleanroom gate run passed (report persisted).
- `onboarding.gate.failed` (onboarding): Cleanroom gate run failed (report persisted).
- `onboarding.completed` (onboarding): Tenant/site activation completed; config versions pinned.
