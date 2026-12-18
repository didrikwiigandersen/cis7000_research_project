#!/bin/bash
# Shared L4 prepare: copies the scaffold into <task>/repo and links the pre-installed
# node_modules from $L4_NODE_MODULES (default $SWEEP/cache/l4/node_modules).
#   prepare_l4.sh <task_dir>
set -euo pipefail; T="$(cd "$1" && pwd)"; C="$(cd "$(dirname "$0")" && pwd)"
S="$C/../_l4_scaffold"; NM=${L4_NODE_MODULES:-${SWEEP:-$HOME/sweep}/cache/l4/node_modules}
if [ ! -d "$NM" ]; then        # install once, shared by all L4 tasks
    mkdir -p "$(dirname "$NM")"; cp "$S/package.json" "$S/package-lock.json" "$(dirname "$NM")/"
    (cd "$(dirname "$NM")" && npm ci --no-audit --no-fund --loglevel=error)
fi
rm -rf "$T/repo"; mkdir -p "$T/repo"
(cd "$S" && tar cf - --exclude=node_modules .) | (cd "$T/repo" && tar xf -)
ln -s "$NM" "$T/repo/node_modules"
