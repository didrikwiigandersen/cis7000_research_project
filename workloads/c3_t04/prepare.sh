#!/bin/bash
# Builds repo/ (ripgrep 14.1.1 with an injected bug) and solution/; pre-fetches crates into
# $CARGO_HOME so the agent can build offline.
set -euo pipefail; W="$(cd "$(dirname "$0")" && pwd)"; cd "$W"
rm -rf repo solution; F=crates/searcher/src/lines.rs
git -c advice.detachedHead=false clone -q --depth 1 --branch 14.1.1 https://github.com/BurntSushi/ripgrep repo
rm -rf repo/.git
mkdir -p solution/$(dirname $F); cp repo/$F solution/$F
sed -i 's/^                if count == 0 {$/                if count <= 1 {/' repo/$F
grep -q '^                if count <= 1 {$' repo/$F
(cd repo && cargo fetch --locked -q)
