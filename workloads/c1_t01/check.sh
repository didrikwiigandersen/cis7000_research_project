#!/bin/bash
set -e; f="$1/README.md"
test -f "$f"
grep -q "wordcount.py" "$f"
grep -q "^## Usage" "$f"
grep -q "^## Example" "$f"
grep -q "python wordcount.py" "$f"
[ "$(wc -l < "$f")" -ge 8 ]
