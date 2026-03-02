# OpenClaw Launch Commands v0.1

Use these as a starting template. Adjust agent IDs/workspace paths to your environment.

## 1) Verify OpenClaw health

```bash
openclaw status
openclaw agents list
```

## 2) Create dedicated agents (if not already present)

```bash
openclaw agents add hospo-core --workspace ~/.openclaw/workspace-hospo-core
openclaw agents add hospo-web --workspace ~/.openclaw/workspace-hospo-web
openclaw agents add hospo-voice --workspace ~/.openclaw/workspace-hospo-voice
openclaw agents add hospo-safety --workspace ~/.openclaw/workspace-hospo-safety
openclaw agents add hospo-reliability --workspace ~/.openclaw/workspace-hospo-reliability
```

## 3) Send master prompt to each agent

```bash
PROMPT_FILE="/path/to/Hospitality-OS/docs/strategy/openclaw_codex_master_prompt_v0.1.txt"
PROMPT="$(cat "$PROMPT_FILE")"

openclaw agent --agent hospo-core --message "$PROMPT

Assigned stories: US-001, US-002, US-003, US-004.
Branch naming: codex/core-<story-id>-<slug>."

openclaw agent --agent hospo-web --message "$PROMPT

Assigned stories: US-005, US-006, US-007.
Branch naming: codex/web-<story-id>-<slug>."

openclaw agent --agent hospo-voice --message "$PROMPT

Assigned stories: US-008, US-009.
Branch naming: codex/voice-<story-id>-<slug>."

openclaw agent --agent hospo-safety --message "$PROMPT

Assigned stories: US-010, US-011, US-012, US-014.
Branch naming: codex/safety-<story-id>-<slug>."

openclaw agent --agent hospo-reliability --message "$PROMPT

Assigned stories: US-013, US-015.
Branch naming: codex/reliability-<story-id>-<slug>."
```

## 4) Poll progress

```bash
openclaw agents list
```

Then review updates in:

- `docs/strategy/hospo_combined_program_log_v0.1.md`

