# OpenClaw + Codex Build Kickoff v0.1

Date: 2026-03-02
Purpose: launch the combined-product build with OpenClaw-managed Codex agents

## 1) Canonical Inputs (Use These Only)

Repository:

- `https://github.com/reety11/Hospitality-OS`

Core strategy and constraints:

- `docs/strategy/hospo_architecture_decision_lock_v0.1.md`
- `docs/strategy/hospo_combined_gap_assessment_v0.1.md`
- `docs/strategy/hospo_combined_execution_backlog_v0.1.md`
- `docs/strategy/hospo_combined_program_log_v0.1.md`

Execution PRD:

- `.agents/tasks/prd-combined-product-foundation-v0.1.json`

## 2) Build Objective

Deliver a coherent combined product:

- OpenClaw = orchestration/control plane
- Hospo-OS = business core and operational source of truth
- Hospo-dash = web review/analytics surface backed by Hospo-OS APIs

## 3) Non-Negotiable Build Rules

- No architecture drift from `hospo_architecture_decision_lock_v0.1.md`.
- Do not reintroduce in-memory-only critical state for production flows.
- Dashboard must not implement parallel operational state.
- Telegram and dashboard must reflect the same Hospo-OS task/report state.
- Every side-effect workflow must be auditable.
- Update `docs/strategy/hospo_combined_program_log_v0.1.md` at start/end of each completed story.

## 4) Suggested Agent Split (Safe Parallelization)

## Agent A — Core API + Domain

- US-001, US-002, US-003, US-004
- Main focus: Hospo-OS API contracts + operational endpoints + audit/idempotency

## Agent B — Dashboard Surface

- US-005, US-006, US-007
- Main focus: replace placeholders and wire Hospo-dash web to Hospo-OS APIs

## Agent C — Voice Runtime

- US-008, US-009
- Main focus: real STT adapter/poller and shift report runtime wiring

## Agent D — Safety Pipeline + Virtual Financial Controller

- US-010, US-011, US-012, US-014
- Main focus: quarantine/frontier scan/scoring/policy + finance workflow

## Agent E — Reliability + Demo Ops

- US-013, US-015
- Main focus: drift detection and demo reset/runbook

## 5) Integration and Merge Discipline

- Branch format: `codex/<workstream>-<story-id>-<short-slug>`
- One PR per story or tightly-coupled story pair.
- No force-push to shared integration branch.
- Merge order:
  1. Agent A contracts/endpoints
  2. Agent C voice runtime
  3. Agent B dashboard wiring
  4. Agent D safety/policy/finance
  5. Agent E drift/demo hardening

## 6) Quality Gates

Minimum gates that must pass for story completion evidence:

- `python3 -m pytest hospo_os/tests/test_action_hub_telegram_inbound.py hospo_os/tests/test_cadence_engine_shift_report_flow.py hospo_os/tests/test_xero_backfill.py hospo_os/tests/test_xero_incremental.py hospo_os/tests/test_connectors_bq_contracts.py -q`
- `cd apps/hospo-dash/services/ingest && python3 -m pytest tests -q`

For service-specific changes, run relevant local suite in touched service before PR.

## 7) OpenClaw Command Pattern (Example)

Use command style from OpenClaw docs:

- `openclaw agents list`
- `openclaw agent --agent <agent-id> --message "<prompt>" --deliver`

Reference:

- [openclaw agents](https://docs.openclaw.ai/cli/agents.md)
- [openclaw agent](https://docs.openclaw.ai/cli/agent.md)

## 8) Handoff Prompt

Use:

- `docs/strategy/openclaw_codex_master_prompt_v0.1.md`

