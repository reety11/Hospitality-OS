#!/usr/bin/env bash
set -euo pipefail
REPO="/Users/amreetkang/.openclaw/workspace-developer/hospo-dash-v2-clean"
STATE="/Users/amreetkang/.openclaw/workspace-developer/memory/hospo-30-33-state.json"
BASE="pr-22-26-reconciled"
mkdir -p "$(dirname "$STATE")"
cd "$REPO"

if [ ! -f "$STATE" ]; then
  cat > "$STATE" <<JSON
{"phase":0,"started":[],"completed":[]}
JSON
fi

WT30="$REPO/.worktrees/hospo-prd30"
if [ ! -d "$WT30" ]; then
  git worktree add -b ralph/prd30-infra-runtime-wiring "$WT30" "$BASE"
fi
cp "$REPO/scripts/ralph/prds_json_30_33/prd30_infra_runtime_wiring.prd.json" "$WT30/scripts/ralph/prd.json"
cd "$WT30"
branch=$(python3 - <<PY
import json
print(json.load(open('scripts/ralph/prd.json'))['branchName'])
PY
)
git checkout -B "$branch"
nohup env MAX_ITERS=500 bash scripts/ralph/ralph_codex.sh >/tmp/hospo-30-33-prd30.log 2>&1 &
echo "STARTED:prd30_infra_runtime_wiring.prd.json:$branch"
