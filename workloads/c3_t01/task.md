This is the source of jq 1.7.1 (a C program). Users report that negative slice start indices
are off by one: `jq -c '.[-2:]' <<< '[1,2,3,4]'` prints `[2,3,4]` instead of `[3,4]`, and
`jq '.[-3:]' <<< '"abcdef"'` prints `"cdef"` instead of `"def"`.

Find and fix the root cause in the C source. Build it with
`./configure --with-oniguruma=builtin --disable-docs && make -j"$(nproc)"`, then confirm the fix
and make sure the full test suite passes with `make -j"$(nproc)" check`.
