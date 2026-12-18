#!/bin/bash
# Run once on a login node.
#   bash scripts/setup_env.sh            # tools venv (pytest, pytest-xdist) - enough for L1/L2
#   bash scripts/setup_env.sh l34        # + Rust and Node toolchains for L3/L4
#   bash scripts/setup_env.sh sglang     # + SGLang venv for the GPU server
#   bash scripts/setup_env.sh l34 sglang # everything
set -euo pipefail
SWEEP=${SWEEP:-$HOME/sweep}
module load python/3.10 2>/dev/null || true
mkdir -p "$SWEEP"/{envs,runs,replays,logs,hf,cache}
python3 -m venv "$SWEEP/envs/tools"
"$SWEEP/envs/tools/bin/pip" install -q --upgrade pip pytest pytest-xdist
echo "tools env ok: $("$SWEEP/envs/tools/bin/python" -m pytest --version)"
for arg in "$@"; do case $arg in
  l34)
    export CARGO_HOME="$SWEEP/cargo" RUSTUP_HOME="$SWEEP/rustup"
    [ -x "$CARGO_HOME/bin/cargo" ] || curl -sSf https://sh.rustup.rs | sh -s -- -y --no-modify-path --profile minimal
    NODE_V=v22.12.0
    if [ ! -x "$SWEEP/node/bin/node" ]; then
      curl -sL "https://nodejs.org/dist/$NODE_V/node-$NODE_V-linux-x64.tar.xz" | tar xJ -C "$SWEEP"
      mv "$SWEEP/node-$NODE_V-linux-x64" "$SWEEP/node"
    fi
    echo "rust: $("$CARGO_HOME/bin/cargo" --version)  node: $("$SWEEP/node/bin/node" --version)"
    for t in gcc g++ make cmake; do command -v $t >/dev/null || echo "WARNING: $t not on PATH (try: module avail $t)"; done
    ;;
  sglang)
    python3 -m venv "$SWEEP/envs/sglang"
    "$SWEEP/envs/sglang/bin/pip" install -q --upgrade pip
    "$SWEEP/envs/sglang/bin/pip" install "sglang[all]"
    echo "sglang env ok"
    ;;
esac; done
