# Contracts (do not change casually)

This folder contains the **stable contracts** that all services and apps must implement.

Changing these creates cross-project breakage, so only change them when a user story explicitly requires it.

## Source of truth
- `docs/spec/02_Data_Sources_and_Data_Model.md` — canonical data model
- `docs/spec/13_Build_Backlog_Ralph_Loops.md` — metrics API shapes + story backlog
- `docs/spec/05_Security_Reliability_Observability.md` — tenant isolation + security requirements

## Intended contents
Over time, we will add/maintain:
- `canonical_schemas.md`
- `metrics_api_contract.json`
- `event_contracts.md`

(If those exist elsewhere, copy them here and treat this directory as canonical.)
