#!/bin/bash
#SBATCH -J sweep_validate
#SBATCH -p genoa-std-mem
#SBATCH --cpus-per-task=8
#SBATCH --time=01:00:00
set -euo pipefail
umask 077
cd "$CODE"
source scripts/env.sh
export TMPDIR=${SLURM_TMPDIR:-/tmp} STUDY_PLATFORM=betty
python3 -u -m scripts.overnight_preflight
