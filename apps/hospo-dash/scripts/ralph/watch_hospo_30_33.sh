#!/usr/bin/env bash
set -euo pipefail
REPO="/Users/amreetkang/.openclaw/workspace-developer/hospo-dash-v2-clean"
STATE="/Users/amreetkang/.openclaw/workspace-developer/memory/hospo-30-33-state.json"
mkdir -p "$(dirname "$STATE")"

proc_in_wt() {
  local wt="$1"
  for p in $(pgrep -f 'bash scripts/ralph/ralph_codex.sh' || true); do
    cwd=$(lsof -a -p "$p" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -n1)
    if [ "$cwd" = "$wt" ]; then
      return 0
    fi
  done
  return 1
}

status_of() {
  local wt="$1"
  if [ ! -f "$wt/scripts/ralph/prd.json" ]; then echo "0 0"; return; fi
  python3 - <<PY
import json
p=json.load(open('$wt/scripts/ralph/prd.json'))
st=p.get('userStories',[])
print(sum(1 for s in st if s.get('passes') is True), sum(1 for s in st if s.get('passes') is False))
PY
}

start_loop() {
  local wt="$1"; local log="$2"
  cd "$wt"
  nohup env MAX_ITERS=500 bash scripts/ralph/ralph_codex.sh >"$log" 2>&1 &
}

start_prd() {
  local wt="$1"; local branch="$2"; local prd="$3"; local log="$4"; local base="$5"
  cd "$REPO"
  if [ ! -d "$wt" ]; then
    git worktree add -b "$branch" "$wt" "$base"
  fi
  cp "$REPO/$prd" "$wt/scripts/ralph/prd.json"
  cd "$wt"
  real_branch=$(python3 - <<PY
import json
print(json.load(open('scripts/ralph/prd.json'))['branchName'])
PY
)
  git checkout -B "$real_branch"
  start_loop "$wt" "$log"
  echo "STARTED:$(basename "$prd"):$real_branch"
}

if [ ! -f "$STATE" ]; then
  "$REPO/scripts/ralph/run_hospo_30_33.sh"
  exit 0
fi
phase=$(python3 - <<PY
import json
print(json.load(open('$STATE')).get('phase',0))
PY
)
BASE="pr-22-26-reconciled"
WT30="$REPO/.worktrees/hospo-prd30"
WT31="$REPO/.worktrees/hospo-prd31"
WT32="$REPO/.worktrees/hospo-prd32"
WT33="$REPO/.worktrees/hospo-prd33"

if [ "$phase" -eq 0 ]; then
  read -r d r <<<"$(status_of "$WT30")"
  if ! proc_in_wt "$WT30"; then start_loop "$WT30" /tmp/hospo-30-33-prd30.log && echo "RESTARTED:ralph/prd30-infra-runtime-wiring"; fi
  echo "STATUS:ralph/prd30-infra-runtime-wiring:$d:$r"
  if [ "$r" -eq 0 ]; then
    echo "COMPLETED:prd30_infra_runtime_wiring.prd.json"
    python3 - <<PY
import json
p='$STATE';d=json.load(open(p));d['phase']=1;json.dump(d,open(p,'w'))
PY
    start_prd "$WT31" "ralph/prd31-web-api-private-invocation" "scripts/ralph/prds_json_30_33/prd31_web_api_private_invocation.prd.json" /tmp/hospo-30-33-prd31.log "$BASE"
    start_prd "$WT32" "ralph/prd32-ingest-bigquery-location" "scripts/ralph/prds_json_30_33/prd32_ingest_bigquery_location.prd.json" /tmp/hospo-30-33-prd32.log "$BASE"
  fi
  exit 0
fi

if [ "$phase" -eq 1 ]; then
  read -r d31 r31 <<<"$(status_of "$WT31")"
  read -r d32 r32 <<<"$(status_of "$WT32")"
  if ! proc_in_wt "$WT31"; then start_loop "$WT31" /tmp/hospo-30-33-prd31.log && echo "RESTARTED:ralph/prd31-web-api-private-invocation"; fi
  if ! proc_in_wt "$WT32"; then start_loop "$WT32" /tmp/hospo-30-33-prd32.log && echo "RESTARTED:ralph/prd32-ingest-bigquery-location"; fi
  echo "STATUS:ralph/prd31-web-api-private-invocation:$d31:$r31"
  echo "STATUS:ralph/prd32-ingest-bigquery-location:$d32:$r32"
  if [ "$r31" -eq 0 ] && [ "$r32" -eq 0 ]; then
    echo "COMPLETED:prd31_web_api_private_invocation.prd.json"
    echo "COMPLETED:prd32_ingest_bigquery_location.prd.json"
    python3 - <<PY
import json
p='$STATE';d=json.load(open(p));d['phase']=2;json.dump(d,open(p,'w'))
PY
    start_prd "$WT33" "ralph/prd33-drift-gates-runtime-wiring" "scripts/ralph/prds_json_30_33/prd33_drift_gates_runtime_wiring.prd.json" /tmp/hospo-30-33-prd33.log "$BASE"
  fi
  exit 0
fi

COMPLETE_FLAG="/Users/amreetkang/.openclaw/workspace-developer/memory/hospo-30-33-sequence-complete.flag"

if [ "$phase" -eq 2 ]; then
  read -r d r <<<"$(status_of "$WT33")"
  if ! proc_in_wt "$WT33"; then start_loop "$WT33" /tmp/hospo-30-33-prd33.log && echo "RESTARTED:ralph/prd33-drift-gates-runtime-wiring"; fi
  echo "STATUS:ralph/prd33-drift-gates-runtime-wiring:$d:$r"
  if [ "$r" -eq 0 ]; then
    echo "COMPLETED:prd33_drift_gates_runtime_wiring.prd.json"
    if [ ! -f "$COMPLETE_FLAG" ]; then
      echo "SEQUENCE_COMPLETE"
      date -u +%FT%TZ > "$COMPLETE_FLAG"
    fi
    python3 - <<PY
import json
p='$STATE';d=json.load(open(p));d['phase']=3;json.dump(d,open(p,'w'))
PY
  fi
  exit 0
fi

if [ ! -f "$COMPLETE_FLAG" ]; then
  echo SEQUENCE_COMPLETE
  date -u +%FT%TZ > "$COMPLETE_FLAG"
fi
