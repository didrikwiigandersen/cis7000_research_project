#!/bin/bash
# Launch a separate C4-only study using the existing Betty environment.
set -euo pipefail
umask 077
: "${STUDY_ACCOUNT:?Set STUDY_ACCOUNT before submitting}"
protocol=${1:-v3}
[[ "$protocol" == v3 || "$protocol" == v4 ]] || exit 2
: "${STUDY_ROOT:?Set STUDY_ROOT to a fresh study with its own code directory}"
export SWEEP="${SWEEP:-$HOME/sweep}" CODE="$STUDY_ROOT/code" STUDY_PLATFORM=betty
[[ "$STUDY_ROOT" == "$SWEEP/studies/"* && ! -L "$STUDY_ROOT" ]]
cd "$CODE"
sha256sum --check --quiet SHA256SUMS
for receipt in source-revision.txt model-verification.json sglang-packages.txt; do
  test -s "$SWEEP/$receipt"
done
test -x "$SWEEP/cache/l4/node_modules/.bin/vitest"
test -x "$SWEEP/cache/l4/node_modules/.bin/vite"
mkdir "$STUDY_ROOT"/{runs,staging,replays,tmp,locks,logs}
cp "$SWEEP"/{source-revision.txt,model-verification.json,sglang-packages.txt} "$STUDY_ROOT/"
cp SHA256SUMS "$STUDY_ROOT/source-sha256.txt"
python3 -B -m harness.campaign init --arm "$protocol"
(cd "$STUDY_ROOT"; sha256sum experiment.json prompt.txt > protocol-sha256.txt)
job=$(sbatch --parsable -A "$STUDY_ACCOUNT" --qos=genoa-std -t 00:20:00 -o "$STUDY_ROOT/logs/%x_%j.out" slurm/overnight_preflight.sbatch)
job=${job%%;*}
echo "C4 validation job $job"
python3 -B -m scripts.overnight_queue start --validation "$job"

