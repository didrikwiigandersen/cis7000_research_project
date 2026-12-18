"""Make a portable, allowlisted code snapshot and source manifest for a Betty study."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import shutil
from datetime import datetime, timezone

REPO=Path(__file__).resolve().parents[1]
MEASUREMENTS=('trace.jsonl','trace.jsonl.samples','check.txt','check.log')


def selection(root):
    """Select every graded failure with nonzero measured tool time and no timeout."""
    hashes={path:digest for digest,path in (line.split("  ",1) for line in
            (root/"SHA256SUMS").read_text().splitlines())}
    with (root/'record_runs.csv').open(newline='') as f:
        rows=list(csv.DictReader(f))
    expected={(f'c{level}_t0{i}',str(rep)) for level in range(1,5)
              for i in range(1,6) for rep in range(1,4)}
    if len(rows)!=len(expected) or {(r['task'],r['rep']) for r in rows}!=expected:
        raise ValueError('Incomplete or duplicated original recording slots')
    index={}
    for row in rows:
        name=row['run']
        if not re.fullmatch(row['task']+r'__rec_c8_r'+row['rep']+r'_j[0-9]+',name):
            raise ValueError('Unexpected source identity')
        if row['valid']!='1' or row['platform']!='betty' or row['sample_status']!='complete':
            raise ValueError(f'Invalid original attempt {name}')
        if row['check']=='fail' and not int(row['timeouts']) and float(row['tool_wall'])>0:
            files={}
            for entry in MEASUREMENTS:
                f=f'runs/{name}/{entry}'
                if hashlib.sha256((root/f).read_bytes()).hexdigest()!=hashes[f]:
                    raise ValueError('Original recording checksum mismatch')
                files[entry]=hashes[f]
            index[name]=files
    if len(index)!=26:
        raise ValueError('Incorrect population for December baseline')
    return index


def prepare(baseline,out):
    index=selection(baseline)
    out.mkdir(mode=0o700,parents=True,exist_ok=False)
    (out/'baseline-index.json').write_text(json.dumps(index,indent=2)+'\n')
    files=[REPO/'README.md',REPO/'requirements.txt']
    for pattern in ('harness/*.py','scripts/*.py','scripts/*.sh','slurm/*.sbatch'):
        files.extend(sorted(REPO.glob(pattern)))
    hashes={}
    for src in files:
        relative=src.relative_to(REPO)
        target=out/relative
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(src,target)
        hashes[str(relative)]=hashlib.sha256(target.read_bytes()).hexdigest()
    (out/'bundle.json').write_text(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(),
        files=hashes),indent=2)+'\n')
    print(f'Prepared {len(index)} original sources and {len(files)} code files in {out}')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',required=True,type=Path)
    parser.add_argument('--out',required=True,type=Path)
    args=parser.parse_args()
    prepare(args.baseline,args.out)
