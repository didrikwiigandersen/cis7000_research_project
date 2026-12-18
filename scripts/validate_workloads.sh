#!/bin/bash
# Acceptance audit. Count every requested task, including missing preparations.
set -euo pipefail
CODE=${CODE:-$(cd "$(dirname "$0")/.." && pwd)}
source "$CODE/scripts/env.sh"
if [ "$#" -eq 0 ]; then
    set -- c{1..4}_t0{1..5}
fi
audit=${AUDIT_DIR:-"$SWEEP/logs/validation_${SLURM_JOB_ID:-$$}"}
mkdir -p "$audit"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/validate.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
ok=0
for t in "$@"; do
    [[ "$t" =~ ^c[1-4]_t0[1-5]$ ]] || { echo "Invalid task $t"; exit 2; }
    w="$CODE/workloads/$t"
    if [ ! -d "$w/repo" ] || [ ! -d "$w/solution" ]; then
        echo "BAD  $t: missing repository or reference"
        continue
    fi
    for phase in starter solution; do
        r="$tmp/$t-$phase"
        # Preserve symlinks and executable bits. Node scratch lacks VAST ACLs.
        cp -R -P "$w/repo" "$r"
        if [ "$phase" = solution ]; then cp -R "$w/solution/." "$r/"; fi
        result=0
        bash "$w/check.sh" "$r" > "$audit/$t.$phase.log" 2>&1 || result=$?
        echo "$t $phase $result" >> "$audit/checks.txt"
        rm -rf -- "$r"
        if [ "$phase" = starter ]; then start=$result; fi
    done
    if [ "$start" -ne 0 ] && [ "$result" -eq 0 ]; then
        echo "ok   $t"
        ok=$((ok+1))
    else
        echo "BAD  $t: starter=$start solution=$result (see $audit)"
    fi
done
echo "Validated $ok/$# workloads"
[ "$ok" -eq "$#" ]
