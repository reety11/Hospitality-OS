#!/usr/bin/env bash
set -euo pipefail
REPO="/Users/amreetkang/.openclaw/workspace-developer/hospo-dash-v2-clean"
WORKTREE="$REPO/.worktrees/hospo-27-29"
STATE="/Users/amreetkang/.openclaw/workspace-developer/memory/hospo-27-29-state.json"
PRD_DIR="$REPO/scripts/ralph/prds_json_27_29"
PRDS=(
  "27_final_infra_scheduling_fixes.prd.json"
  "28_ingest_bq_location_and_raw_extracts.prd.json"
  "29_private_api_service_to_service_auth.prd.json"
)
mkdir -p "$(dirname "$STATE")"
if [ ! -f "$STATE" ]; then echo '{"index":0}' > "$STATE"; fi
if [ ! -d "$WORKTREE" ]; then "$REPO/scripts/ralph/run_hospo_27_29_sequence.sh"; exit 0; fi
idx=$(python3 - <<PY
import json
print(json.load(open('$STATE')).get('index',0))
PY
)
if [ "$idx" -ge "${#PRDS[@]}" ]; then echo SEQUENCE_COMPLETE; exit 0; fi
cd "$WORKTREE"
if [ ! -f scripts/ralph/prd.json ]; then "$REPO/scripts/ralph/run_hospo_27_29_sequence.sh"; exit 0; fi
read -r done rem branch <<<"$(python3 - <<PY
import json
p=json.load(open('scripts/ralph/prd.json'))
st=p.get('userStories',[])
print(sum(1 for s in st if s.get('passes') is True), sum(1 for s in st if s.get('passes') is False), p.get('branchName',''))
PY
)"
running_in_worktree=0
for p in $(pgrep -f 'bash scripts/ralph/ralph_codex.sh' || true); do
  cwd=$(lsof -a -p "$p" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -n1)
  if [ "$cwd" = "$WORKTREE" ]; then
    running_in_worktree=1
    break
  fi
done

if [ "$running_in_worktree" -eq 0 ]; then
  if nohup env MAX_ITERS=500 bash scripts/ralph/ralph_codex.sh > /tmp/hospo-27-29-ralph.log 2>&1 & then
    echo "RESTARTED:$branch"
  else
    echo "RESTART_FAILED:$branch"
  fi
fi
echo "STATUS:$branch:$done:$rem"
if [ "$rem" -eq 0 ]; then
  echo "COMPLETED:${PRDS[$idx]}"
  next=$((idx+1))
  python3 - <<PY
import json
p='$STATE';d=json.load(open(p));d['index']=$next;json.dump(d,open(p,'w'))
PY
  if [ "$next" -lt "${#PRDS[@]}" ]; then
    cp "$PRD_DIR/${PRDS[$next]}" scripts/ralph/prd.json
    nbranch=$(python3 - <<PY
import json
print(json.load(open('scripts/ralph/prd.json')).get('branchName',''))
PY
)
    git checkout -B "$nbranch"
    nohup env MAX_ITERS=500 bash scripts/ralph/ralph_codex.sh > /tmp/hospo-27-29-ralph.log 2>&1 &
    echo "STARTED:${PRDS[$next]}:$nbranch"
  else
    echo SEQUENCE_COMPLETE
  fi
fi