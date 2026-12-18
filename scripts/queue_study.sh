#!/bin/bash
# Queue one coordinated inference + CPU job, or replay arrays. No bulk reruns.
set -euo pipefail
umask 077
export CODE=${CODE:-$HOME/agent-sweep} SWEEP=${SWEEP:-$HOME/sweep}
export STUDY_PLATFORM=betty
cd "$CODE"
source scripts/env.sh
mode=${1:-pilot}
account="${STUDY_ACCOUNT:?Set STUDY_ACCOUNT before submitting}"
exec 9>"$SWEEP/logs/submission.lock"
flock -n 9
live=$(squeue -u "$USER" -h -o '%F %j')
# Recordings and arrays share only immutable, atomically published traces.
if [[ "$mode" == pilot || "$mode" == record ]] && grep -Eq ' study_(pilot|record)' <<<"$live"; then
    echo 'An existing recording job is still active.' >&2
    exit 1
fi
submit() {
    local message id
    message=$(sbatch --parsable "$@" 2>>"$SWEEP/logs/submissions.log") ||
        { tail -12 "$SWEEP/logs/submissions.log" >&2; return 1; }
    id=$(tail -1 <<<"$message")
    id=${id%%;*}
    [[ $id =~ ^[0-9]+$ ]] || { echo "$message" >&2; return 1; }
    submitted_id=$id
    printf '%s %s %s\n' "$(date -Is)" "$mode" "$id" | tee -a "$SWEEP/logs/submitted.txt"
}
case $mode in
pilot|record)
    part=${GPU_PARTITION:-b200-mig90}
    case "$part" in b200-mig90) qos=mig;; dgx-b200) qos=dgx;; *) exit 2;; esac
    duration=${STUDY_TIME:-02:00:00}
    deps=()
    if [[ -n "${VALIDATION_JOB:-}" ]]; then
        deps+=(--dependency="afterok:$VALIDATION_JOB" --kill-on-invalid-dep=yes)
    else
        test -f "$SWEEP/logs/validation_$(cat "$SWEEP/logs/validation.id")/validated"
    fi
    if [[ -n "${STUDY_DEADLINE:-}" ]]; then deps+=(--deadline="$STUDY_DEADLINE"); fi
    if [[ -n "${STUDY_BEGIN:-}" ]]; then deps+=(--begin="$STUDY_BEGIN"); fi
    submit -A "$account" -J "study_$mode" -o "$SWEEP/logs/%x_%j.out" \
        -p "$part" --qos="$qos" --gres=gpu:1 -t "$duration" "${deps[@]}" slurm/study.sbatch "$mode"
    gpu=$submitted_id
    submit -A "$account" -J "study_${mode}_cpu" -p genoa-std-mem --qos=genoa-std \
        -n 1 -c 16 -t "$duration" --dependency="after:$gpu" --kill-on-invalid-dep=yes \
        --export="ALL,GPU_JOB=$gpu" -o "$SWEEP/logs/%x_%j.out" slurm/study_cpu.sbatch "$mode" ||
        { scancel "$gpu"; exit 1; }
    ;;
replay|pilot-replay|priority-replay)
    list=$(mktemp "$SWEEP/logs/cells.XXXXXXXX")
    : > "$list.active"
    # Exclude whole active arrays. Already published cells are independently
    # excluded by study.py. If an array failed, a later sweep fills its gaps.
    while read -r array job; do
        [[ "$job" =~ ^study_replay_[0-9]+$ ]] || continue
        [[ "$array" =~ ^[0-9]+$ && -s "$SWEEP/logs/array_$array.cells" ]] || {
            echo "Untracked replay array $array. Inspect its assignment before submitting." >&2
            exit 1
        }
        cat "$SWEEP/logs/array_$array.cells" >> "$list.active"
    done <<<"$(sort -u <<<"$live")"
    python3 harness/study.py orders --cohort "$mode" > "$list"
    for size in 1 8 64 2 4 16 32; do
        awk -v n="$size" 'FILENAME == ARGV[1] {queued[$0]=1;next} $2 == n && !($0 in queued)' \
            "$list.active" "$list" > "$list.$size"
        count=$(wc -l < "$list.$size")
        (( count > 0 )) || continue
        submit -A "$account" -J "study_replay_$size" -c "$size" -p genoa-std-mem \
            -t "${STUDY_REPLAY_TIME:-04:00:00}" --array="0-$((count-1))%2" -o "$SWEEP/logs/%x_%A_%a.out" \
            --export=ALL,CELLS="$list.$size" slurm/study_replay.sbatch
        cp "$list.$size" "$SWEEP/logs/array_$submitted_id.cells"
    done
    ;;
*) echo 'Expected pilot, record, pilot-replay, priority-replay, or replay' >&2; exit 2;;
esac
