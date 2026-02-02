# Telegram Router Implementation Log

## Context
- Goal: add a single Telegram webhook endpoint that routes updates to Action Hub or Cadence.
- Reason: Telegram allows only one webhook URL per bot.
- Requirement: keep a separate task log outside the Ralph loop.

## Decisions
- Use a router at `/integrations/telegram/webhook` and keep the cadence endpoint as legacy/manual.
- Route to Cadence only when the update is clearly cadence-related (callback prefixes, `/weeklyreview`, or an active cadence session).
- Default to Action Hub for everything else.
- Build shared in-memory identity/onboarding state between Action Hub and Cadence when handlers are auto-built by `create_app`.

## Tasks
- [x] Pause the active Ralph loop to avoid concurrent edits.
- [x] Add router helpers to `hospo_os/app.py`.
- [x] Build shared Telegram handler dependencies for Action Hub + Cadence in `create_app`.
- [x] Update webhook endpoint to route to the correct handler.
- [x] Verify the loop is stopped, restart if needed.

## Progress
- 2026-02-02: Paused Ralph loop before code edits.
- 2026-02-02: Added router helpers and shared handler builder in `hospo_os/app.py`.
- 2026-02-02: Updated `/integrations/telegram/webhook` to route updates between Action Hub and Cadence.
- 2026-02-02: Restarted Ralph loop after router changes (log: `.ralph/runs/xero_loop_20260202-142426.log`).
