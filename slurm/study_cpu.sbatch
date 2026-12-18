#!/bin/bash
# Eligible when the GPU job starts. Wait for authenticated model readiness.
set -euo pipefail
umask 077
cd "$CODE"
source scripts/env.sh
export STUDY_PLATFORM=betty STUDY_DEDICATED_CGROUP=0
state="${STUDY_ROOT:-$SWEEP}/tmp/pair_$GPU_JOB"
mkdir -p "$state"
trap 'touch "$state/done"; if [[ -n ${pulse:-} ]]; then kill "$pulse" 2>/dev/null || true; fi' EXIT
for _ in {1..600}; do
    [[ ! -e $state/stopped ]] || { echo "GPU stopped"; exit 1; }
    [[ ! -e $state/ready ]] || break
    sleep 5
done
[[ -s $state/url && -s $state/token && -e $state/ready ]] || { echo "Missing GPU readiness"; exit 1; }
export OPENAI_BASE_URL=$(cat "$state/url") STUDY_KEY_FILE=$state/token
touch "$state/active"
while sleep 30; do touch "$state/active"; done &
pulse=$!
if [[ -n ${STUDY_ROOT:-} ]]; then
    python3 -u -m harness.campaign record
else
    python3 -u harness/study.py "$1"
fi
