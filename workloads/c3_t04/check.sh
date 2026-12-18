#!/bin/bash
# Pass = the searcher crate's tests pass and the release binary prints correct before-context.
set -e; cd "$1"; export CARGO_NET_OFFLINE=true; J=$(nproc)
cargo build --release -j"$J" -q
out=$(printf 'a\nb\nc\nd\nmatch\n' | ./target/release/rg -B 2 match)
[ "$out" = "$(printf 'c\nd\nmatch')" ]
cargo test -j"$J" -q -p grep-searcher >/dev/null 2>&1
