# Hospo Architecture Decision Lock v0.1

Date: 2026-03-02
Status: Locked for execution unless explicitly revised

## 1) Platform Boundary (Locked)

- **OpenClaw is the control plane**:
  - channel ingress/egress (Telegram and later channels)
  - orchestration, scheduling, routing, session management
  - operational safety controls at gateway/process level
- **Hospo-OS is the business core**:
  - Action Hub and Shift Report domain logic
  - task/inbox/report state machines and policies
  - canonical API contracts and persistence ownership
- **Hospo-dash is the review surface**:
  - operator/manager web UX
  - reads/writes operational state through Hospo-OS APIs only

## 2) Source of Truth (Locked)

- **Postgres** = transactional source of truth for tasks, inbox, reports, approvals, bindings.
- **BigQuery** = analytics/marts and historical reporting.
- **GCS** = raw payload/evidence/attachments/audio objects.

No parallel operational state in dashboard services.

## 3) Lobster Usage Policy (Locked)

Reference: [OpenClaw Lobster docs](https://docs.openclaw.ai/tools/lobster)

- **Mandatory use of Lobster** for side-effecting workflows where correctness and resumability matter:
  - approval-driven state transitions
  - escalations/notifications with business impact
  - connector run-control actions (backfill/replay/repair)
- **Optional use of Lobster** for read-only or low-risk summary jobs.
- All Lobster-managed workflows must persist:
  - step status
  - resume token/correlation id
  - outcome + reason code

## 4) Confidence and Action Policy (Locked Baseline)

Until revised by explicit policy tuning:

- **High confidence**: `>= 0.90`
  - low-risk operational actions may auto-apply (if policy says allowed)
- **Medium confidence**: `0.75 - 0.89`
  - ask follow-up/confirmation, then apply
- **Low confidence**: `< 0.75`
  - route to Inbox Review, no auto-action
- **Finance-sensitive actions**:
  - default **approval required** regardless of confidence in v0.1

All decisions must include reason codes in payload + audit/event logs.

## 5) Voice Shift Report Runtime Contract (Locked)

- Flow: record -> confirm/re-record -> async STT submit -> next question -> transcript update -> rewrite -> manual edit -> submit.
- Completion mechanism: **app poller path** (not callback/webhook).
- Failure behavior: typed fallback, no state loss, explicit user prompt.

## 6) Integration Rule (Locked)

- Telegram and dashboard must be views over the same Hospo-OS domain state.
- Any dashboard mutation must call Hospo-OS API; no direct bypass to custom side stores.

## 7) Release Gates (Locked)

Demo-ready requires:

- onboarding works
- To-Do/Inbox task loop works in Telegram
- same task state visible in dashboard
- voice shift report can be submitted and viewed structurally in dashboard

Production-ready baseline additionally requires:

- no critical in-memory runtime state
- replay-safe connector operations
- confidence-gated policy enforcement
- runbooks for recovery paths

