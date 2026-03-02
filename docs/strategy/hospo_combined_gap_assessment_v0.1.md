# Hospo Combined Gap Assessment v0.1

Date: 2026-03-02
Scope: `hospo_os` + `apps/hospo-dash` + OpenClaw adoption path

## 1) Executive Read

The codebase already has strong building blocks, but the product is not yet a unified system.

- `hospo_os` is the most mature runtime (Telegram flows, onboarding, Xero connector, Postgres stores).
- `apps/hospo-dash` has useful analytics and ingestion assets, but its core dashboard shell is still thin for Hospo-OS operations.
- OpenClaw is not yet integrated as a first-class orchestration/control plane in runtime code.

## 2) What Is Verified Working Today

## 2.1 Hospo-OS

- Telegram Action Hub routing and command aliases are implemented in `hospo_os/action_hub/telegram_inbound.py`.
- Reply keyboard for primary navigation exists in `hospo_os/action_hub/telegram_alerts.py`.
- Postgres-backed stores and startup table init path are wired in `hospo_os/app.py` and `hospo_os/storage/postgres_stores.py`.
- Xero connector flows and validation artifacts are present (`hospo_os/connectors/xero/*`, `docs/connectors/xero/*`).
- Targeted tests pass for key paths:
  - Action Hub + cadence + Xero tests:
    `python3 -m pytest hospo_os/tests/test_action_hub_telegram_inbound.py hospo_os/tests/test_cadence_engine_shift_report_flow.py hospo_os/tests/test_virtual_controller_xero_connector.py hospo_os/tests/test_xero_backfill.py hospo_os/tests/test_xero_incremental.py -q`
  - Connector contract tests:
    `python3 -m pytest hospo_os/tests/test_connectors_bq_contracts.py -q`

## 2.2 Hospo-dash

- API has real endpoints for dashboard aggregates and pubs lead workflows in `apps/hospo-dash/services/api/src/hospo_dash_api/app.py`.
- Ingest service has meaningful test coverage; test suite passes from service directory:
  - `cd apps/hospo-dash/services/ingest && python3 -m pytest tests -q` (133 passed).
- Pubs pages are built beyond scaffold (`apps/hospo-dash/apps/web/app/pubs/*`).

## 3) Critical Gaps Blocking a Unified Sellable Product

## G-01: No shared canonical product boundary between Hospo-OS and Hospo-dash

- There is currently no runtime integration layer between `hospo_os` and `apps/hospo-dash`.
- Hospo-dash does not yet consume Action Hub/Shift Report domain APIs from Hospo-OS.

Impact: Product feels like two separate systems rather than one platform.

## G-02: Dashboard shell for core hospitality ops is still placeholder-level

- `apps/hospo-dash/apps/web/app/dashboard/page.tsx` is still placeholder content.
- No To-Do/Inbox/Shift Report review experience is wired in Hospo-dash web.

Impact: Hard to demo the "single operating surface" story to operators.

## G-03: Shift report voice flow is not end-to-end live yet

- `services/stt_faster_whisper/main.py` exists, but Hospo-OS app wiring does not currently instantiate a real `TranscriptionService`.
- In `hospo_os/cadence_engine/shift_report_flow.py`, voice capture can submit a transcription job only if a transcription service is injected; current app wiring in `hospo_os/app.py` does not inject one.

Impact: Voice capture UX exists, but live automated transcription in production runtime is incomplete.

## G-04: OpenClaw best-practice modules are not implemented in runtime code

- No explicit intake -> quarantine -> frontier scan -> score -> decide -> act -> log -> improve pipeline module exists yet.
- No explicit confidence-band policy engine with reason codes exists as a shared module.

Impact: Automation safety and explainability are weaker than target operating model.

## G-05: Monorepo quality gates are not harmonized

- Top-level `./scripts/validate.sh` fails due Ruff violations and mixed standards across imported Hospo-dash files.
- Hospo-dash API tests currently fail in this environment without service-level bootstrap (`hospo_dash_api` path/deps not provisioned in root runtime).

Impact: CI and local confidence are inconsistent; delivery speed suffers.

## G-06: Toast connector is code-complete in structure, not field-validated end-to-end

- Connector module exists under `hospo_os/connectors/toast/*`.
- No live credentialed validation run exists yet in this repo state.

Impact: Connector demo story depends on mocked/non-live behavior until credentials are available.

## 4) Immediate Decisions (Recommended)

- Keep `hospo_os` as operational system-of-record API for Action Hub + Shift Reports.
- Treat Hospo-dash web as operator review/analytics surface consuming Hospo-OS APIs.
- Adopt OpenClaw as orchestration and channel runtime, not as primary transactional database.
- Standardize quality gates per service first, then add monorepo aggregate gate.

## 5) Definition of "Combined Product Ready for Live Demo"

All must be true:

- Telegram user can onboard, create task, process To-Do/Inbox, and submit shift report.
- Shift report voice answers transcribe and rewrite automatically, with manual edit before submit.
- Task and shift report data are visibly persisted in Postgres and visible in dashboard surfaces.
- Dashboard displays confidence + reason codes for automated classifications.
- At least one "Virtual Financial Controller" workflow runs with confidence gating and approval path.

