#!/bin/bash
set -euo pipefail
umask 077
cd "$CODE"
export STUDY_PLATFORM=betty
python3 -u -m scripts.overnight_queue reconcile
