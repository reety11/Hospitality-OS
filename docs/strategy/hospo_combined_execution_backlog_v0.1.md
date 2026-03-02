# Hospo Combined Execution Backlog v0.1

Date: 2026-03-02
Purpose: concrete delivery sequence for one combined product

## 1) Product Promise (Non-Technical)

For a hospitality operator, the product must deliver:

- One place to run daily operations (Telegram To-Do + Inbox).
- One place to review performance and decisions (web dashboard).
- One "virtual admin team" that proposes actions with confidence and clear reasons, and escalates when unsure.

## 2) Workstream Structure

## WS-A Core Product Runtime (Hospo-OS API + Domain)

Target outcomes:

- Canonical task/inbox/shift-report API contracts.
- Durable Postgres persistence and auditable state transitions.
- No critical dependency on in-memory runtime for production profile.

Key outputs:

- API endpoints for To-Do/Inbox/task actions.
- API endpoints for shift report status, details, and structured answers.
- Idempotency and audit events on all mutating actions.

## WS-B Telegram Operator UX

Target outcomes:

- Stable keyboard-first navigation (To-Do, Inbox, Create Task, Help).
- Reliable onboarding/invite/binding flow.
- Shift report wizard that supports voice + transcription + rewrite + manual edit.

Key outputs:

- Finalized callback and command behavior.
- Voice capture path with confirm/re-record, then async transcription update.
- Final review before submit.

## WS-C Dashboard Surface (Hospo-dash)

Target outcomes:

- Dashboard shows operational data from Hospo-OS, not disconnected placeholders.
- To-Do/Inbox/Shift Report review screens usable in client demos.

Key outputs:

- Replace placeholder `/dashboard` with real pages.
- Add Action Hub and Shift Report views backed by Hospo-OS APIs.
- Add connector health/freshness/status panel.

## WS-D OpenClaw Orchestration and Safety Layer

Target outcomes:

- Explicit intake -> quarantine -> frontier scan -> score -> decide -> act -> log -> improve pipeline.
- Confidence-gated automation policy with reason codes.

Key outputs:

- Quarantine module for untrusted inbound payloads.
- Frontier scan pass (higher-capability model route) for subtle risk/opportunity detection.
- Score-band action policy (escalate, ask, auto, ignore) with audit.

## WS-E Connectors + Data Reliability

Target outcomes:

- Xero remains signed off with replay-safe behavior.
- Toast reaches "credential-ready, mock-proven" completeness, then live validation when credentials arrive.

Key outputs:

- Connector runbooks and replay procedures.
- Drift checks between connector cursors and upstream timestamps.

## WS-F Virtual Admin Employees

Target outcomes:

- First production candidate: Virtual Financial Controller.
- Agent has identity, scope, escalation policy, and audit trail.

Key outputs:

- Financial controller queue and recommendation payloads.
- Approval-required actions for medium/high risk operations.

## 3) Delivery Sequence

## Phase 1 (Days 1-7): Unify Product Spine

- [ ] Finalize canonical contracts: task, inbox item, shift report, confidence payload.
- [ ] Add Hospo-OS API endpoints required by web dashboard.
- [ ] Replace dashboard placeholder with Action Hub summary and shift report list.
- [ ] Wire service-level quality gates and bootstrap docs.

Exit criteria:

- Telegram action -> Postgres -> dashboard reflection verified for at least one task and one shift report.

## Phase 2 (Days 8-14): Voice + Confidence Controls

- [ ] Implement real transcription adapter and poller path.
- [ ] Add LLM rewrite step with fallback behavior and edit-before-submit UX.
- [ ] Add confidence reason codes in API payloads.
- [ ] Add score-band policy hooks (escalate/ask/auto/ignore).

Exit criteria:

- Voice shift report demo works live from phone and writes structured data.

## Phase 3 (Days 15-24): OpenClaw Safety Pipeline + Virtual Financial Controller

- [ ] Add quarantine and frontier scan modules.
- [ ] Add scoring rubric and action policy mapping.
- [ ] Ship Virtual Financial Controller queue and approvals.
- [ ] Add drift detection jobs (connector freshness and channel state parity).

Exit criteria:

- At least one financial workflow runs end-to-end with confidence gates and approval routing.

## Phase 4 (Days 25-30): Demo Hardening and Sales Readiness

- [ ] Seed/reset script for demo tenant.
- [ ] Golden-script walkthrough from onboarding to task completion to shift report to dashboard proof.
- [ ] Observability panel and runbook for common failures.

Exit criteria:

- Repeatable demo in under 10 minutes without manual DB patching.

## 4) Sub-Agent Parallelization Rules

Safe to run in parallel:

- WS-C dashboard build and WS-E connector enhancements.
- WS-B Telegram UX refinements and WS-D OpenClaw safety modules.

Do not run in parallel against same domain files:

- Anything touching `hospo_os/action_hub/*` concurrently.
- Anything changing shared schemas/contracts concurrently.

## 5) Detailed Program TODO + Changelog

Track detailed daily execution in:

- `docs/strategy/hospo_combined_program_log_v0.1.md`

