"""Copy C4 inputs and scripts to a new cluster working directory.

From a clean Linux checkout, create the workload list outside this repository:
    git ls-files -z -- workloads | xargs -0 sha256sum > "$SWEEP/workloads.sha256"
    python3 scripts/prepare_c4.py --receipt "$SWEEP/workloads.sha256" --out "$STUDY_ROOT/code"
"""
from pathlib import Path
import hashlib
import shutil
import argparse
import re

REPO = Path(__file__).resolve().parents[1]


def prepare(receipt, out):
    files = {}
    for line in receipt.read_text().splitlines():
        expected, name = line.split("  ", 1)
        if not name.startswith(("workloads/_l4_", "workloads/c4_t0")):
            continue
        path = REPO / name
        if (".." in path.parts or not re.fullmatch(r"workloads/(?:_l4_(?:common|scaffold)|c4_t0[1-5])/[\w./-]+", name)
                or path.is_symlink() or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest() != expected):
            raise ValueError(f"Unexpected workload version: {name}")
        files[name] = expected
    for level in range(1,6):
        for req in ("ref/api.test.js","ref/ui.test.jsx","task.md","check.sh","solution/server/app.js","solution/client/App.jsx"):
            if f"workloads/c4_t0{level}/{req}" not in files:
                raise ValueError(f"Missing input {level} {req}")
    workload_count = len(files)
    for pattern in ("harness/*.py", "scripts/overnight_preflight.py", "scripts/overnight_queue.py",
                    "scripts/prepare_c4.py", "slurm/overnight_*.sbatch", "slurm/study*.sbatch",
                    "scripts/env.sh", "scripts/submit_c4.sh"):
        for path in sorted(REPO.glob(pattern)):
            files[str(path.relative_to(REPO))] = hashlib.sha256(path.read_bytes()).hexdigest()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for path in files:
        dest = out / path
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(REPO / path, dest)
    (out / "SHA256SUMS").write_text("".join(f"{sha}  {path}\n" for path,sha in sorted(files.items())))
    print(f"Prepared {len(files)} files including {workload_count} verified workload files.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.receipt, args.out)

