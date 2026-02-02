# Production Readiness TODO

Focus: close the top blockers identified in the review before production rollout.

## Critical
- [ ] Replace all in-memory stores with persistent backends (invites, bindings, tasks, forecasts, shift reports, onboarding, event/audit logs). Define and wire a production data store per domain.
- [ ] Implement a real Telegram outbound client (send/edit/pin/unpin/delete/invite) and wire it into default handlers.
- [ ] Implement production GCS client + signed URLs and BigQuery client adapters; wire into services that currently use InMemory clients.
- [ ] Implement a production secrets manager (KMS/Secret Manager) and migrate connector credentials to encrypted storage.
- [ ] Remove webhook auth defaults ("dev-secret") and fail fast if required secrets/envs are missing.
- [ ] Replace request-supplied actor_id auth with verified authentication/authorization (token or signed webhook identity).

## High
- [ ] Add transactional/locking safeguards for invite claims and shift report section claims (single-use token enforcement and section claim exclusivity).
- [ ] Implement Xero connector and canonical data ingestion pipeline; wire to Virtual Controller and onboarding health checks.
- [ ] Implement POS/reservations connectors for covers/sales and integrate into forecasting inputs.
- [ ] Add persistent idempotency store to prevent duplicate processing across restarts/workers.

## Medium
- [ ] Add failure recovery/compensation for multi-step flows (state updates + Telegram messaging), or wrap with transactional outbox.
- [ ] Refactor metrics wiring to avoid private-attribute introspection; expose explicit interfaces for required stores.
- [ ] Enforce fail-fast config validation for CoreSettings and other critical envs (no silent defaults in production).

## Testing & Ops
- [ ] Add concurrency tests for invite claims and shift report section claims.
- [ ] Add integration tests for Telegram outbound + GCS/BigQuery adapters.
- [ ] Add soak tests for multi-worker state consistency.
