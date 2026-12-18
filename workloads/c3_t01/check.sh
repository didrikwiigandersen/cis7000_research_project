#!/bin/bash
# Pass = jq builds, slices are correct, and the test suite passes.
set -e; cd "$1"; J=$(nproc)
[ -f Makefile ] || ./configure --with-oniguruma=builtin --disable-docs >/dev/null
make -j"$J" >/dev/null 2>&1
[ "$(echo '[1,2,3,4]' | ./jq -c '.[-2:]')" = "[3,4]" ]
[ "$(echo '"abcdef"' | ./jq -c '.[-3:]')" = '"def"' ]
make -j"$J" check >/dev/null 2>&1
