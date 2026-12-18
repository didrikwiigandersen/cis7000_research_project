#!/bin/bash
# Builds repo/ (yaml-cpp 0.8.0 with an injected bug) and solution/ in this workload folder.
set -euo pipefail; W="$(cd "$(dirname "$0")" && pwd)"; cd "$W"
rm -rf repo solution; F=src/convert.cpp
git -c advice.detachedHead=false clone -q --depth 1 --branch 0.8.0 https://github.com/jbeder/yaml-cpp repo
rm -rf repo/.git
mkdir -p solution/$(dirname $F); cp repo/$F solution/$F
sed -i 's/return firstcaps \&\& (IsEntirely(rest, IsLower) || IsEntirely(rest, IsUpper));/return firstcaps \&\& IsEntirely(rest, IsLower);/' repo/$F
grep -q 'return firstcaps && IsEntirely(rest, IsLower);' repo/$F
printf 'build*/\n' >> repo/.gitignore
