#!/bin/bash
# Runs the pristine reference tests (ref/) against the agent's repo.
set -e; W="$(cd "$(dirname "$0")" && pwd)"
cd "$1" && PYTHONPATH="$1" python3 -m pytest -q -p no:cacheprovider "$W/ref"
