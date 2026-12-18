#!/bin/bash
# Builds repo/ (networkx 3.4.2 with an injected bug) and solution/ in this workload folder.
set -euo pipefail; W="$(cd "$(dirname "$0")" && pwd)"; cd "$W"
rm -rf repo solution; F=networkx/algorithms/shortest_paths/weighted.py
git -c advice.detachedHead=false clone -q --depth 1 --branch networkx-3.4.2 https://github.com/networkx/networkx repo
rm -rf repo/.git
mkdir -p solution/$(dirname $F); cp repo/$F solution/$F
sed -i 's/            elif u not in seen or vu_dist < seen\[u\]:/            elif u not in seen:/' repo/$F
grep -q '            elif u not in seen:$' repo/$F
