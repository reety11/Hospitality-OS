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
<<<<<<< Updated upstream
- Started US-003 (core) — implement Action Hub read/write API endpoints. (2026-03-02 19:00 GMT)
- Completed US-003 (core) — implemented Action Hub read/write API endpoints (todo list, inbox, task actions).
  - Files: `hospo_os/app.py`
  - Tests: all gates passed
- Started US-004 (core) — implement Shift Report read API endpoints. (2026-03-02 19:15 GMT)
- Completed US-004 (core) — implemented Shift Report read API endpoints (list + detail).
  - Files: `hospo_os/app.py`
  - Tests: all gates passed
>>>>>>> Stashed changes
