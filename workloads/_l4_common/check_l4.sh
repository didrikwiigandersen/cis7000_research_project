#!/bin/bash
# Shared L4 acceptance check: hidden API + UI tests, then a production build.
#   check_l4.sh <repo> <ref_dir>
set -e; R="$1"; REF="$2"; C="$(cd "$(dirname "$0")" && pwd)"
cd "$R"; rm -rf __hidden__; cp -r "$REF" __hidden__
trap 'rm -rf "$R/__hidden__"' EXIT
npx vitest run --config "$C/vitest.hidden.config.js" --root "$R" --reporter=dot
npx vite build --logLevel error --outDir /tmp/l4_dist_$$ && rm -rf /tmp/l4_dist_$$
