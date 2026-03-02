# AGENTS.md (HospoDash V2 Clean)

## Purpose
This repo is a clean rebuild of HospoDash V2 using the Ralph loop pattern.

## Ground rules for agents
- **One story per run.**
- **Do not change contracts** under `docs/contracts/` unless a story explicitly asks.
- Prefer small, reviewable commits.

## Canonical commands
- Quality gate: `make check`
- Typical flow: `make fmt` → `make check`
- Run services (when implemented): `make dev-api`, `make dev-web`

## Quality gate
- Primary gate: `make check` (added in Foundation PRD).
- If `make check` is not present yet, run the closest equivalent and record what you ran in `scripts/ralph/progress.txt`.

## Layout
- `docs/spec/` — product/build pack (reference)
- `docs/contracts/` — stable contracts used by all components
- `docs/vendor/` — pinned vendor API docs
- `scripts/ralph/` — loop runner + prompt + progress
