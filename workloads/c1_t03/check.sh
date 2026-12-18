#!/bin/bash
set -e; cd "$1"
! grep -rq user_name --exclude-dir=.git .
grep -q username schema.json; grep -q username client.py; grep -q username docs/api.md
python3 -c "import json; json.load(open('schema.json'))"
