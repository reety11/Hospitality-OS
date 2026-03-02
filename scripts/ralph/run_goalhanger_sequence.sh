#!/usr/bin/env bash
set -euo pipefail

REPO="/Users/amreetkang/.openclaw/workspace-developer/hospo-dash-v2-clean"
WORKTREE="$REPO/.worktrees/goalhanger-seq"
PRD_DIR="$REPO/scripts/ralph/prds_json_goalhanger"
STATE_FILE="/Users/amreetkang/.openclaw/workspace-developer/memory/goalhanger-seq-state.json"
BASE_BRANCH="pr-22-26-reconciled"

PRDS=(
  "prd-00-audit.prd.json"
  "prd-01-foundation.prd.json"
  "prd-02-canonical-model.prd.json"
  "prd-03-connectors.prd.json"
  "prd-04-transform-quality-cost.prd.json"
  "prd-05-serving-api.prd.json"
  "prd-06-frontend.prd.json"
  "prd-07-reconciliation.prd.json"
)

mkdir -p "$(dirname "$STATE_FILE")"
cd "$REPO"

if [ ! -d "$WORKTREE" ]; then
  git worktree add -b ralph/goalhanger-prd-00 "$WORKTREE" "$BASE_BRANCH"
fi

if [ ! -f "$STATE_FILE" ]; then
  cat > "$STATE_FILE" <<JSON
{"index":0,"started":[],"completed":[]}
JSON
fi

index=$(python3 - <<PY
import json
print(json.load(open('$STATE_FILE')).get('index',0))
PY
)

if [ "$index" -ge "${#PRDS[@]}" ]; then
  echo "SEQUENCE_COMPLETE"
  exit 0
fi

prd_file="${PRDS[$index]}"
src="$PRD_DIR/$prd_file"
if [ ! -f "$src" ]; then
  echo "MISSING_PRD_FILE:$src"
  exit 1
fi

cp "$src" "$WORKTREE/scripts/ralph/prd.json"
branch=$(python3 - <<PY
import json
print(json.load(open('$WORKTREE/scripts/ralph/prd.json')).get('branchName',''))
PY
)

cd "$WORKTREE"
git checkout -B "$branch"

# start loop if not running in this worktree
if ! pgrep -f "$WORKTREE.*ralph_codex.sh" >/dev/null 2>&1; then
  nohup env MAX_ITERS=500 bash scripts/ralph/ralph_codex.sh > /tmp/goalhanger-seq-ralph.log 2>&1 &
fi

echo "STARTED:$prd_file:$branch"
