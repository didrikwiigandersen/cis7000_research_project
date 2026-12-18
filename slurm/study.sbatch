#!/bin/bash
# GPU service for a paired CPU job. Submit using scripts/queue_study.sh.
set -euo pipefail
umask 077
export CODE=${CODE:-$HOME/agent-sweep} SWEEP=${SWEEP:-$HOME/sweep}
export STUDY_PLATFORM=betty STUDY_DEDICATED_CGROUP=0
jobroot=${STUDY_ROOT:-$SWEEP}
cd "$CODE"
phase=${1:-pilot}
[[ "$phase" == pilot || "$phase" == record ]] || exit 2
validation_id=${VALIDATION_JOB:-}
if [[ -z "$validation_id" && -f "$jobroot/logs/validation.id" ]]; then
    validation_id=$(cat "$jobroot/logs/validation.id")
fi
if [[ ! $validation_id =~ ^[1-9][0-9]*$ || ! -f "$jobroot/logs/validation_$validation_id/validated" ]]; then
    echo "Missing complete workload validation for the selected job" >&2
    exit 1
fi
grep -q 'MODEL_READY b2cff646eb4bb1d68355c01b18ae02e7cf42d120' "$SWEEP/logs/cache-model.log"
export HF_HOME="$SWEEP/hf" HF_HUB_OFFLINE=1 MODEL_PATH="$SWEEP/hf/b2cff646eb4bb1d68355c01b18ae02e7cf42d120"
export CUDA_HOME=/vast/parcc/spack/sw/apps/linux-sapphirerapids/cuda-13.1.0_590.44.01
export PATH="$CUDA_HOME/bin:$PATH"
export BIND_HOST=$(hostname -s)
export PORT=$((22000 + SLURM_JOB_ID % 13000))
export OPENAI_BASE_URL="http://$BIND_HOST:$PORT/v1"
state=$jobroot/tmp/pair_$SLURM_JOB_ID
mkdir -p "$state"
printf '%s\n' "${SLURM_JOB_END_TIME:-$(( $(date +%s) + 7200 ))}" > "$state/end_epoch"
export STUDY_KEY_FILE=$state/token
python3 -c 'import secrets; print(secrets.token_hex(32))' > "$STUDY_KEY_FILE"
cleanup() {
    if [[ -n "${server:-}" ]]; then
        kill "$server" 2>/dev/null || true
        wait "$server" || true
    fi
    rm -f -- "$STUDY_KEY_FILE" "$state/ready"
    touch "$state/stopped"
}
trap cleanup EXIT
echo "Job $SLURM_JOB_ID on $BIND_HOST ($phase)"
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv
"$SWEEP/envs/sglang/bin/python" -u harness/serve.py > "$jobroot/logs/server_$SLURM_JOB_ID.log" 2>&1 &
server=$!
# A listening socket is insufficient. Wait for an actual model listing, then
# probe streamed inference from the CPU worker before taking timed observations.
ready=false
# The first FlashInfer build on a B200 can consume much of the pilot startup.
# Hugging Face weights are already local. Bound cold compilation plus loading.
startup_deadline=$((SECONDS+2700))
while (( SECONDS < startup_deadline )); do
    kill -0 "$server" || { echo "Model server exited early"; exit 1; }
    if python3 - <<'PY'
from harness import relay,study
from pathlib import Path
import os
try:
    relay.probe(os.environ['OPENAI_BASE_URL'],Path(os.environ['STUDY_KEY_FILE']).read_text().strip(),
                study.MODEL,timeout=20)
except Exception:
    raise SystemExit(1)
PY
    then ready=true; break; fi
    sleep 5
done
"$ready" || { echo "Server readiness timed out"; exit 1; }
printf '%s\n' "$OPENAI_BASE_URL" > "$state/url"
touch "$state/ready"
# The dependent CPU job can wait in the queue. Do not pay for idle GPU time indefinitely.
for _ in {1..120}; do
    [[ ! -f $state/done ]] || exit 0
    [[ ! -f $state/active ]] || break
    kill -0 "$server" || exit 1
    sleep 10
done
[[ -f $state/active ]] || { echo "CPU worker did not become available in 20 minutes"; exit 1; }
while [[ ! -f $state/done ]]; do
    kill -0 "$server" || exit 1
    if [[ -z "$(find "$state/active" -mmin -5 -print)" ]]; then
        echo 'CPU worker lost its heartbeat'; exit 1
    fi
    sleep 10
done
