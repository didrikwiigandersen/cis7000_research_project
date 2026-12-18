#!/bin/bash
# Run once on a login node (needs network): downloads the L3 source repos, injects the bugs,
# pre-fetches Rust crates and installs the shared L4 node_modules. L1/L2 need no preparation.
#   bash scripts/prepare_workloads.sh            # all c3_* and c4_*
#   bash scripts/prepare_workloads.sh c3_t01     # one task
set -euo pipefail
CODE=${CODE:-$(cd "$(dirname "$0")/.." && pwd)}
source "$CODE/scripts/env.sh"; unset CARGO_NET_OFFLINE npm_config_offline   # network allowed here
tasks=${*:-$(cd "$CODE/workloads" && ls -d c3_* c4_*)}
for t in $tasks; do echo "preparing $t"; bash "$CODE/workloads/$t/prepare.sh"; done
echo "done"
