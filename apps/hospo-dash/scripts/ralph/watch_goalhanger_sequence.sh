#!/usr/bin/env bash
set -euo pipefail

REPO="/Users/amreetkang/.openclaw/workspace-developer/hospo-dash-v2-clean"
WORKTREE="$REPO/.worktrees/goalhanger-seq"
PRD_DIR="$REPO/scripts/ralph/prds_json_goalhanger"
STATE_FILE="/Users/amreetkang/.openclaw/workspace-developer/memory/goalhanger-seq-state.json"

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

if [ ! -f "$STATE_FILE" ]; then
  cat > "$STATE_FILE" <<JSON
{"index":0,"started":[],"completed":[],"lastError":""}
JSON
fi

if [ ! -d "$WORKTREE" ]; then
  "$REPO/scripts/ralph/run_goalhanger_sequence.sh"
  exit 0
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

cd "$WORKTREE"
if [ ! -f scripts/ralph/prd.json ]; then
  "$REPO/scripts/ralph/run_goalhanger_sequence.sh"
  exit 0
fi

read -r done remaining branch project <<<"$(python3 - <<PY
import json
p=json.load(open('scripts/ralph/prd.json'))
stories=p.get('userStories',[])
done=sum(1 for s in stories if s.get('passes') is True)
rem=sum(1 for s in stories if s.get('passes') is False)
print(done, rem, p.get('branchName',''), p.get('project','').replace(' ','_'))
PY
)"

# ensure loop running
if ! pgrep -f "$WORKTREE.*ralph_codex.sh" >/dev/null 2>&1; then
  if nohup env MAX_ITERS=500 bash scripts/ralph/ralph_codex.sh > /tmp/goalhanger-seq-ralph.log 2>&1 & then
    echo "RESTARTED:$branch"
  else
    echo "RESTART_FAILED:$branch"
  fi
fi

echo "STATUS:$branch:$done:$remaining"

if [ "$remaining" -eq 0 ]; then
  old_index="$index"
  next_index=$((index+1))
  python3 - <<PY
import json
p='$STATE_FILE'
d=json.load(open(p))
idx=d.get('index',0)
if idx < len(d.get('completed',[])):
    pass
cur='${PRDS[$index]}'
if cur not in d.get('completed',[]):
    d.setdefault('completed',[]).append(cur)
d['index']=$next_index
json.dump(d,open(p,'w'))
PY
  echo "COMPLETED:${PRDS[$old_index]}"

  if [ "$next_index" -lt "${#PRDS[@]}" ]; then
    next_prd="${PRDS[$next_index]}"
    cp "$PRD_DIR/$next_prd" scripts/ralph/prd.json
    next_branch=$(python3 - <<PY
import json
print(json.load(open('scripts/ralph/prd.json')).get('branchName',''))
PY
)
    git checkout -B "$next_branch"
    nohup env MAX_ITERS=500 bash scripts/ralph/ralph_codex.sh > /tmp/goalhanger-seq-ralph.log 2>&1 &
    echo "STARTED:$next_prd:$next_branch"
  else
    echo "SEQUENCE_COMPLETE"
  fi
fi
