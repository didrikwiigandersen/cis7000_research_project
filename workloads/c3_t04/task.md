This is the source of ripgrep 14.1.1 (Rust). Before-context is short by one line:
`printf 'a\nb\nc\nd\nmatch\n' | rg -B 2 match` prints only `d` and `match`, but it should print
`c`, `d` and `match`. The same happens with -C.

Find and fix the root cause. Build with `cargo build --release -j"$(nproc)"` and verify the fix
with the built binary (target/release/rg). Then run the test suite with `cargo test -j"$(nproc)"`
and make sure everything passes. Dependencies are already downloaded; there is no network, so
cargo runs offline.
