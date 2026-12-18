# Sourced by every job and helper script: puts the tool environment on PATH and makes
# cargo / npm work offline from the caches filled by prepare_workloads.sh.
SWEEP=${SWEEP:-$HOME/sweep}
source "$SWEEP/envs/tools/bin/activate"
[ -d "$SWEEP/node/bin" ] && export PATH="$SWEEP/node/bin:$PATH"
export CARGO_HOME="$SWEEP/cargo" RUSTUP_HOME="$SWEEP/rustup"
[ -d "$CARGO_HOME/bin" ] && export PATH="$CARGO_HOME/bin:$PATH"
export L4_NODE_MODULES="$SWEEP/cache/l4/node_modules"
export CARGO_NET_OFFLINE=true npm_config_offline=true
