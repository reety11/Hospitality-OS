#!/usr/bin/env bash
set -euo pipefail

# Ralph-style loop runner for Codex CLI (non-interactive).
# Requires: npm i -g @openai/codex
#
# Usage:
#   bash scripts/ralph/ralph_codex.sh
#
# Stop with Ctrl+C any time.

# Default to a single iteration so we respect “one story per run”.
# You can override by setting MAX_ITERS (e.g., MAX_ITERS=10).
MAX_ITERS="${MAX_ITERS:-1}"
PROMPT_FILE="scripts/ralph/prompt_codex.md"

if ! command -v codex >/dev/null 2>&1; then
  echo "ERROR: codex CLI not found. Install with: npm i -g @openai/codex"
  exit 1
fi

if [ ! -f "$PROMPT_FILE" ]; then
  echo "ERROR: Missing $PROMPT_FILE"
  exit 1
fi

for ((i=1; i<=MAX_ITERS; i++)); do
  echo "=== Ralph(Codex) iteration $i/$MAX_ITERS ==="
  # --full-auto allows edits; default is read-only.
  # Allow Codex to perform git operations (create branches/commits) and modify files.
  # Note: --dangerously-bypass-approvals-and-sandbox is mutually exclusive with --full-auto.
  OUT="$(codex exec --dangerously-bypass-approvals-and-sandbox "$(cat "$PROMPT_FILE")")" || true
  echo "$OUT"

  if echo "$OUT" | grep -q "<promise>complete</promise>"; then
    echo "All tasks complete."
    exit 0
  fi
done

echo "Reached MAX_ITERS=$MAX_ITERS without completion."
exit 1
