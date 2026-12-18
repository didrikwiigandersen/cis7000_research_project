#!/bin/bash
#SBATCH -J sweep_validate
#SBATCH -p genoa-std-mem
#SBATCH --cpus-per-task=8
#SBATCH --time=01:30:00
set -euo pipefail
umask 077
export CODE=${CODE:-$HOME/agent-sweep} SWEEP=${SWEEP:-$HOME/sweep}
export AUDIT_DIR=$SWEEP/logs/validation_$SLURM_JOB_ID
export OMP_NUM_THREADS=$SLURM_CPUS_PER_TASK MAKEFLAGS=-j$SLURM_CPUS_PER_TASK PYTEST_XDIST_AUTO_NUM_WORKERS=$SLURM_CPUS_PER_TASK
export TMPDIR=${SLURM_TMPDIR:-/tmp}
cd "$CODE"
source scripts/env.sh
mkdir -p "$AUDIT_DIR"
for program in python3 cmake gcc g++ make cargo node npm git bwrap; do command -v "$program"; done
nproc
python3 -m pytest --version
bwrap --ro-bind / / --dev /dev --proc /proc --unshare-net --unshare-pid -- /bin/true
bash scripts/validate_workloads.sh "$@"
if [[ $# == 0 ]]; then
    # Only a successful full run can replace the last known-good validation.
    touch "$AUDIT_DIR/validated"
    pointer=$(mktemp "$SWEEP/logs/.validation.id.XXXXXXXX")
    printf '%s\n' "$SLURM_JOB_ID" > "$pointer"
    mv -f -- "$pointer" "$SWEEP/logs/validation.id"
fi
