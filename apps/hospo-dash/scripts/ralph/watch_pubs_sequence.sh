#!/usr/bin/env bash
set -euo pipefail

REPO="/Users/amreetkang/.openclaw/workspace-developer/hospo-dash-v2-clean"
PRD_DIR="$REPO/scripts/ralph/prds_json_pubs"
STATE="/Users/amreetkang/.openclaw/workspace-developer/memory/pubs-sequence-state.json"
COMPLETE_FLAG="/Users/amreetkang/.openclaw/workspace-developer/memory/pubs-sequence-complete.flag"
LOG="/tmp/pubs-sequence-ralph.log"

mkdir -p "$(dirname "$STATE")"

PRDS=(
  "prd00_project_charter_data_contracts.prd.json"
  "prd01_pubs_foundations.prd.json"
  "prd02_ingest_osm_pubs.prd.json"
  "prd03_ingest_fhrs_pubs.prd.json"
  "prd04_ingest_licensing_registers.prd.json"
  "prd05_build_premises_canonical.prd.json"
  "prd06_companieshouse_matching.prd.json"
  "prd07_ranking_api_export.prd.json"
  "prd08_web_leads_ui.prd.json"
  "prd09_pubs_pipeline_infra.prd.json"
  "prd10_ingest_voa_ratinglist.prd.json"
  "prd11_ingest_planning_signals.prd.json"
  "prd12_manual_title_workflow.prd.json"
)

py_state_init='import json,sys; p=sys.argv[1]; json.dump({"idx":0,"started":[],"completed":[],"restart_fail_streak":0,"restart_failed_notified_for":""}, open(p,"w"))'
if [ ! -f "$STATE" ]; then
  python3 -c "$py_state_init" "$STATE"
fi

S=$(python3 - <<PY
import json
s=json.load(open('$STATE'))
print(int(s.get('idx',0)))
print(int(s.get('restart_fail_streak',0)))
print(s.get('restart_failed_notified_for',''))
PY
)
IDX=$(echo "$S" | sed -n '1p')
RESTART_FAIL_STREAK=$(echo "$S" | sed -n '2p')
RESTART_FAILED_NOTIFIED_FOR=$(echo "$S" | sed -n '3p')

TOTAL="${#PRDS[@]}"

proc_running() {
  pgrep -f "bash scripts/ralph/ralph_codex.sh" >/dev/null 2>&1
}

status_counts() {
  if [ ! -f "$REPO/scripts/ralph/prd.json" ]; then
    echo "0 0"
    return
  fi
  python3 - <<PY
import json
p=json.load(open('$REPO/scripts/ralph/prd.json'))
st=p.get('userStories',[])
done=sum(1 for s in st if s.get('passes') is True)
rem=sum(1 for s in st if s.get('passes') is False)
print(done, rem)
PY
}

current_branch_from_prd() {
  python3 - <<PY
import json
p=json.load(open('$REPO/scripts/ralph/prd.json'))
print(p.get('branchName',''))
PY
}

start_loop() {
  cd "$REPO"
  nohup env MAX_ITERS=500 bash scripts/ralph/ralph_codex.sh >"$LOG" 2>&1 &
}

set_state() {
  python3 - <<PY
import json
p='$STATE'
s=json.load(open(p))
s.update($1)
json.dump(s, open(p,'w'))
PY
}

mark_started() {
  local prd="$1"; local branch="$2"
  python3 - <<PY
import json
p='$STATE'; s=json.load(open(p))
prd='$prd'; branch='$branch'
key=f"{prd}:{branch}"
if key not in s.get('started',[]):
  s.setdefault('started',[]).append(key)
  print(f"STARTED:{prd}:{branch}")
json.dump(s, open(p,'w'))
PY
}

mark_completed() {
  local prd="$1"
  python3 - <<PY
import json
p='$STATE'; s=json.load(open(p))
if '$prd' not in s.get('completed',[]):
  s.setdefault('completed',[]).append('$prd')
  print('COMPLETED:$prd')
json.dump(s, open(p,'w'))
PY
}

if [ "$IDX" -ge "$TOTAL" ]; then
  if [ ! -f "$COMPLETE_FLAG" ]; then
    echo "SEQUENCE_COMPLETE"
    date -u +%FT%TZ > "$COMPLETE_FLAG"
  fi
  exit 0
fi

PRD_FILE="${PRDS[$IDX]}"
PRD_PATH="$PRD_DIR/$PRD_FILE"

if [ ! -f "$PRD_PATH" ]; then
  echo "RESTART_FAILED:missing-prd-$PRD_FILE"
  exit 0
fi

# Bootstrap current PRD if needed
if [ ! -f "$REPO/scripts/ralph/prd.json" ]; then
  cp "$PRD_PATH" "$REPO/scripts/ralph/prd.json"
fi

CURRENT_BRANCH="$(current_branch_from_prd)"
TARGET_BRANCH="$(python3 - <<PY
import json
print(json.load(open('$PRD_PATH')).get('branchName',''))
PY
)"

if [ "$CURRENT_BRANCH" != "$TARGET_BRANCH" ]; then
  cd "$REPO"
  cp "$PRD_PATH" "$REPO/scripts/ralph/prd.json"
  git checkout -B "$TARGET_BRANCH" >/dev/null 2>&1 || true
  mark_started "$PRD_FILE" "$TARGET_BRANCH"
fi

read -r DONE REM <<<"$(status_counts)"
echo "STATUS:$TARGET_BRANCH:$DONE:$REM"

if [ "$REM" -eq 0 ]; then
  mark_completed "$PRD_FILE"
  NEXT_IDX=$((IDX+1))
  python3 - <<PY
import json
p='$STATE'; s=json.load(open(p)); s['idx']=$NEXT_IDX; s['restart_fail_streak']=0; s['restart_failed_notified_for']=''; json.dump(s, open(p,'w'))
PY

  if [ "$NEXT_IDX" -ge "$TOTAL" ]; then
    if [ ! -f "$COMPLETE_FLAG" ]; then
      echo "SEQUENCE_COMPLETE"
      date -u +%FT%TZ > "$COMPLETE_FLAG"
    fi
    exit 0
  fi

  NEXT_PRD_FILE="${PRDS[$NEXT_IDX]}"
  NEXT_PRD_PATH="$PRD_DIR/$NEXT_PRD_FILE"
  NEXT_BRANCH="$(python3 - <<PY
import json
print(json.load(open('$NEXT_PRD_PATH')).get('branchName',''))
PY
)"

  cd "$REPO"
  cp "$NEXT_PRD_PATH" "$REPO/scripts/ralph/prd.json"
  git checkout -B "$NEXT_BRANCH" >/dev/null 2>&1 || true
  mark_started "$NEXT_PRD_FILE" "$NEXT_BRANCH"
  start_loop || true
  exit 0
fi

if ! proc_running; then
  if start_loop; then
    python3 - <<PY
import json
p='$STATE'; s=json.load(open(p)); s['restart_fail_streak']=0; s['restart_failed_notified_for']=''; json.dump(s, open(p,'w'))
PY
  else
    NEW_STREAK=$((RESTART_FAIL_STREAK+1))
    python3 - <<PY
import json
p='$STATE'; s=json.load(open(p)); s['restart_fail_streak']=$NEW_STREAK; json.dump(s, open(p,'w'))
PY
    if [ "$NEW_STREAK" -ge 2 ] && [ "$RESTART_FAILED_NOTIFIED_FOR" != "$TARGET_BRANCH" ]; then
      echo "RESTART_FAILED:$TARGET_BRANCH"
      python3 - <<PY
import json
p='$STATE'; s=json.load(open(p)); s['restart_failed_notified_for']='$TARGET_BRANCH'; json.dump(s, open(p,'w'))
PY
    fi
  fi
fi
