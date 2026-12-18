#!/bin/bash
set -euo pipefail
umask 077
cd "$CODE"
source scripts/env.sh
export STUDY_PLATFORM=betty STUDY_DEDICATED_CGROUP=1
read -r run n < <(sed -n "$((SLURM_ARRAY_TASK_ID+1))p" "$CELLS")
[[ "$n" == "$SLURM_CPUS_PER_TASK" ]]
if [[ -n ${STUDY_ROOT:-} ]]; then
    exec python3 -u -m harness.campaign cell --arm "$CAMPAIGN_ARM" --cell "$run" "$n"
fi
exec python3 -u harness/study.py cell --cell "$run" "$n"
