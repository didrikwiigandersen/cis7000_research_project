#!/bin/bash
# Builds repo/ (fmt 11.0.2 with an injected bug) and solution/ in this workload folder.
set -euo pipefail; W="$(cd "$(dirname "$0")" && pwd)"; cd "$W"
rm -rf repo solution; F=include/fmt/format.h
git -c advice.detachedHead=false clone -q --depth 1 --branch 11.0.2 https://github.com/fmtlib/fmt repo
rm -rf repo/.git
mkdir -p solution/$(dirname $F); cp repo/$F solution/$F
sed -i 's/"\\x1f\\x1f\\x00\\x01" : "\\x00\\x1f\\x00\\x01"/"\\x1f\\x1f\\x00\\x00" : "\\x00\\x1f\\x00\\x00"/' repo/$F
grep -qF '"\x1f\x1f\x00\x00" : "\x00\x1f\x00\x00"' repo/$F
printf 'build*/\n' >> repo/.gitignore
