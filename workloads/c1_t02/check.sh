#!/bin/bash
set -e; f="$1/config.yaml"
grep -Eq '^  host: localhost$' "$f"
grep -Eq '^  port: 8080$' "$f"
grep -Eq '^  debug: false$' "$f"
! grep -q hostname "$f"
grep -Eq '^  level: info$' "$f"
grep -Eq '^  file: /var/log/app.log$' "$f"
