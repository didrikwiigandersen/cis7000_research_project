#!/bin/bash
set -e
python3 - "$1" <<'PY'
import csv, json, sys, os
d = sys.argv[1]
exp = [dict(r, age=int(r["age"])) for r in csv.DictReader(open(os.path.join(d, "data.csv")))]
assert json.load(open(os.path.join(d, "data.json"))) == exp
PY
