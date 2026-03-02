# Hospo Combined Program Log v0.1

## Active TODO

- [ ] WS-A: publish canonical API contract for task/inbox/shift-report payloads
- [ ] WS-A: add endpoint-level idempotency and audit assertions for mutating APIs
- [ ] WS-B: complete live STT adapter wiring in app runtime (not test-only)
- [ ] WS-B: complete shift-report final review/edit/submit UX pass
- [ ] WS-C: replace dashboard placeholder and wire Action Hub data views
- [ ] WS-C: add connector health/freshness cards
- [ ] WS-D: implement quarantine module for untrusted ingress
- [ ] WS-D: implement frontier scan and score-band action policy module
- [ ] WS-E: complete Toast live validation when credentials are available
- [ ] WS-F: implement Virtual Financial Controller review queue + approval actions
- [ ] Demo Ops: add seed/reset script and one-command demo bootstrap

## Changelog

## 2026-03-02

- Added combined codebase gap assessment:
  - `docs/strategy/hospo_combined_gap_assessment_v0.1.md`
- Added phased execution backlog:
  - `docs/strategy/hospo_combined_execution_backlog_v0.1.md`
- Initialized this program TODO/changelog file for compaction-safe continuity.
- Added architecture decision lock:
  - `docs/strategy/hospo_architecture_decision_lock_v0.1.md`
- Added OpenClaw execution handoff docs:
  - `docs/strategy/openclaw_codex_build_kickoff_v0.1.md`
  - `docs/strategy/openclaw_codex_master_prompt_v0.1.md`
  - `docs/strategy/openclaw_codex_master_prompt_v0.1.txt`
  - `docs/strategy/openclaw_launch_commands_v0.1.md`
- Started US-002 (core) — canonical Action Hub + Shift Report API contract docs. (2026-03-02 18:43 GMT)
- Completed US-002 (core) — published versioned contract docs for Action Hub + Shift Reports.
  - Files: `docs/contracts/hospo_os_operational_api_v0.1.md`, `docs/contracts/hospo_os_operational_api.latest.md`, `README.md`, `apps/hospo-dash/README.md`
  - Tests:
    - `python3 -m pytest hospo_os/tests/test_action_hub_telegram_inbound.py hospo_os/tests/test_cadence_engine_shift_report_flow.py hospo_os/tests/test_xero_backfill.py hospo_os/tests/test_xero_incremental.py hospo_os/tests/test_connectors_bq_contracts.py -q` (pass)
    - `cd apps/hospo-dash/services/ingest && python3 -m pytest tests -q` (`133 passed`)
