#!/bin/bash
set -e; f="$1/CHANGELOG.md"
grep -q "^# Changelog" "$f"
a=$(grep -n "^## \[1.1.0\]" "$f" | cut -d: -f1); b=$(grep -n "^## \[1.0.0\]" "$f" | cut -d: -f1)
[ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ]
grep -q "^### Added" "$f"; grep -q "^### Fixed" "$f"
grep -qi "json export" "$f"; grep -qi "dark mode" "$f"; grep -qi "timezone" "$f"
