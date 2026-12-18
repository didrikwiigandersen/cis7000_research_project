#!/bin/bash
# Builds repo/ (jq 1.7.1 with an injected bug) and solution/ in this workload folder.
set -euo pipefail; W="$(cd "$(dirname "$0")" && pwd)"; cd "$W"
rm -rf repo solution; mkdir -p solution/src
curl -sL https://github.com/jqlang/jq/releases/download/jq-1.7.1/jq-1.7.1.tar.gz | tar xz
mv jq-1.7.1 repo
cp repo/src/jv_aux.c solution/src/jv_aux.c
sed -i 's/if (dstart < 0)    dstart += len;/if (dstart < 0)    dstart += len - 1;/' repo/src/jv_aux.c
grep -q 'dstart += len - 1;' repo/src/jv_aux.c   # injection must have applied
