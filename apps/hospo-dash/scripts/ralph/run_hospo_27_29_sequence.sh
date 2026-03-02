#!/usr/bin/env bash
set -euo pipefail
REPO="/Users/amreetkang/.openclaw/workspace-developer/hospo-dash-v2-clean"
WORKTREE="$REPO/.worktrees/hospo-27-29"
STATE="/Users/amreetkang/.openclaw/workspace-developer/memory/hospo-27-29-state.json"
PRD_DIR="$REPO/scripts/ralph/prds_json_27_29"
BASE="pr-22-26-reconciled"
PRDS=(
  "27_final_infra_scheduling_fixes.prd.json"
  "28_ingest_bq_location_and_raw_extracts.prd.json"
  "29_private_api_service_to_service_auth.prd.json"
)
mkdir -p "$(dirname "$STATE")"
cd "$REPO"
if [ ! -d "$WORKTREE" ]; then
  git worktree add -b ralph/hospo-prd27 "$WORKTREE" "$BASE"
fi
if [ ! -f "$STATE" ]; then echo '{"index":0}' > "$STATE"; fi
idx=$(python3 - <<PY
import json
print(json.load(open('$STATE')).get('index',0))
PY
)
if [ "$idx" -ge "${#PRDS[@]}" ]; then echo SEQUENCE_COMPLETE; exit 0; fi
cp "$PRD_DIR/${PRDS[$idx]}" "$WORKTREE/scripts/ralph/prd.json"
branch=$(python3 - <<PY
import json
print(json.load(open('$WORKTREE/scripts/ralph/prd.json')).get('branchName',''))
PY
)
cd "$WORKTREE"
git checkout -B "$branch"
if ! pgrep -f "$WORKTREE.*ralph_codex.sh" >/dev/null 2>&1; then
  nohup env MAX_ITERS=500 bash scripts/ralph/ralph_codex.sh > /tmp/hospo-27-29-ralph.log 2>&1 &
fi
echo "STARTED:${PRDS[$idx]}:$branch"