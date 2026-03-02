# How to build Hospo Dash with Codex + Ralph-style PRDs (layman-friendly)

This pack gives you:
- 4 PRDs (human readable) in `/prds/*.md`
- 4 Ralph-format task lists (`prd.json`) in `/prds_json/*.prd.json`

The Ralph-format JSON is designed so an agent can repeatedly:
1) pick the next smallest task,
2) implement it,
3) run checks,
4) commit,
5) mark that task as done.

## The big picture (plain English)
- **Codex app** is your “mission control”. It can run multiple agents in parallel and isolate them using **worktrees** (separate copies of your repo).  
- The **Ralph pattern** is the discipline: “only do one small task at a time, verify it, commit it, then move on.”

### Recommended order
1) PRD 00 Foundation (must run first)
2) After PRD 00 is merged to `main`, you can run PRD 01/02/03 in parallel worktrees.

---

## Option A (recommended): Use the Codex app + Worktrees (parallel agents, simplest)

### 1) Open your local repo in Codex
In the Codex app, “Add new project” means **choose your local folder** (it does not open GitHub directly).

### 2) Create one worktree per PRD
For each PRD you want to run:
- Create a new Codex thread in **Worktree** mode.
- Base it on your `main` branch.
- Name the branch exactly like the PRD’s `branchName` (example: `ralph/foundation`).

### 3) Put the right PRD JSON where the agent expects it
Inside that worktree:
- Copy the PRD JSON you want into: `scripts/ralph/prd.json`

Example:
- Copy `prds_json/00_foundation.prd.json` → `scripts/ralph/prd.json`

### 4) Start the agent
Paste the contents of `scripts/ralph/prompt_codex.md` into the Codex thread, and hit send.

The agent should:
- implement 1 story,
- run `make check`,
- commit,
- mark `passes:true` for that story,
- append to `scripts/ralph/progress.txt`,
- then stop (so you can review), OR you can ask it to continue.

### 5) Merging
When all stories in a PRD are `passes:true`:
- Review diff
- Run `make check` one more time yourself
- Merge to `main`

---

## Option B: Run a fully automated loop from the terminal (more “hands off”)

### Requirements
- You must have a Git repo (Codex requires this)
- You must have Codex CLI installed
  - `npm i -g @openai/codex` then run `codex` once to sign in

### How to run
1) Checkout the PRD branch
2) Ensure `scripts/ralph/prd.json` is the PRD you want
3) Run:

```bash
bash scripts/ralph/ralph_codex.sh
```

This script will run `codex exec --full-auto ...` repeatedly until the agent prints `<promise>complete</promise>`.

---

## What you can do without Toast/OpenTable credentials
- Build the entire platform end-to-end using fixture data.
- Seed demo tenants and show the UI.
- Deploy to GCP (minus the real vendor syncs).
- Implement connector code and tests against fixtures so that adding credentials later is mostly configuration.

---

## If you get stuck
Common failure modes:
- Story is too big → split it into 2–4 smaller stories.
- Checks don’t exist yet (`make check`) → do PRD 00 first, which creates them.
- Merge conflicts between parallel worktrees → reduce parallelism (run 2 worktrees instead of 4), or merge more often.
