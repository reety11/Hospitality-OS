# scripts/ralph

This folder is the “agent loop control room”.

It exists so a developer (or an agent) can repeatedly:
- select the next failing user story from `prd.json`
- implement only that story
- run the repo quality gate (`make check`)
- record progress in `progress.txt`

## Files
- `prompt_codex.md` — the prompt you paste into a Codex thread (or feed into `codex exec`)
- `prd.json` — the current PRD task list (Ralph format). You copy one of the PRDs from `prds_json/*.prd.json` into this path.
- `progress.txt` — append-only log of learnings and what’s been completed
- `ralph_codex.sh` — optional script to run multiple iterations automatically using Codex CLI

## How to start a PRD
1) Pick a PRD JSON from `prds_json/`
2) Copy it to `scripts/ralph/prd.json`
3) Checkout the branch specified inside `prd.json` as `branchName`
4) Run the loop:
   - Codex app: paste `prompt_codex.md` into a Codex thread and run
   - Codex CLI: `bash scripts/ralph/ralph_codex.sh`

## Running a single iteration (manual)
1) Confirm you are on the branch named in `scripts/ralph/prd.json` (`branchName`).
2) Read these files first:
   - `AGENTS.md`
   - `docs/contracts/README.md`
   - `scripts/ralph/prd.json`
   - `scripts/ralph/progress.txt` (start with “Codebase Patterns”)
3) Pick the highest-priority user story where `passes` is `false`.
4) Implement only that story.
5) Run `make check`.
6) If checks pass:
   - commit with message: `<US-ID> <short title>`
   - set `passes` to `true` for that story in `scripts/ralph/prd.json`
   - append a short summary to `scripts/ralph/progress.txt`

## Important rules
- One user story per agent run
- Always run `make check` before marking `passes:true`
- Do not edit contract docs unless the story explicitly requires it
