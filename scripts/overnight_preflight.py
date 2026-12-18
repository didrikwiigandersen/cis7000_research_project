"""Betty preflight on compute node. Never modify starter, reference or baseline runs."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from harness import study, campaign, experiment


def historical_setup(assets):
    historical = Path(os.environ["OLDFAIL"])
    source = Path.home()/"agent-sweep"/"workloads"
    workloads = study.CODE/"workloads"
    if not workloads.exists():
        with tempfile.TemporaryDirectory(dir=study.CODE) as tmp:
            shutil.copytree(source, Path(tmp)/"workloads", symlinks=True,
                            ignore=lambda path,names: {"node_modules"} if Path(path).name=="_l4_scaffold" else set())
            (Path(tmp)/"workloads").rename(workloads)
    assert all((workloads/f"c4_t0{i}"/"repo/node_modules").is_dir() for i in range(1,6))
    index=json.loads((study.CODE/"baseline-index.json").read_text())
    assert len(index)==26
    for name, files in index.items():
        origin=assets/"runs"/name
        dest=historical/"runs"/name
        if not dest.exists():
            with tempfile.TemporaryDirectory(dir=historical/"staging") as tmp:
                shutil.copytree(origin, Path(tmp)/name, symlinks=True)
                (Path(tmp)/name).rename(dest)
        for rel,sha in files.items():
            if hashlib.sha256((dest/rel).read_bytes()).hexdigest()!=sha:
                raise RuntimeError(f"baseline mismatch {name}/{rel}")
        row=study.validated_record(historical,dest)
        assert row["check"]=="fail" and row["tool_wall"]>0 and not row["timeouts"]
    print("Verified 26 source recordings against original SHA-256 digests",flush=True)


def prepare_c4(assets):
    """Create fresh web-app starters using the original scaffold and offline cache."""
    modules = study.c4_modules(assets)
    workloads = study.CODE / 'workloads'
    for task in campaign.C4_TASKS:
        target = workloads / task / 'repo'
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                repo = Path(tmp) / 'repo'
                shutil.copytree(workloads / '_l4_scaffold', repo)
                (repo / 'node_modules').symlink_to(modules, target_is_directory=True)
                repo.rename(target)
        study.check_c4_start(target, assets)


def main():
    assets = Path(os.environ["SWEEP"])
    output = Path(os.environ["STUDY_ROOT"])
    job = os.environ["SLURM_JOB_ID"]
    cpus = sorted(os.sched_getaffinity(0))
    assert len(cpus) == 8
    logs = output/"logs"/("validation_"+job)
    logs.mkdir()
    workloads = study.CODE/"workloads"
    if experiment.read(output)['protocol'] in ('v3','v4'):
        campaign.activate(output)
        prepare_c4(assets)
        tasks = campaign.C4_TASKS
    else:
        historical_setup(assets)
        tasks = [f'c{c}_t0{i}' for c in (3,4) for i in range(1,6)]
    for task in tasks:
        w=workloads/task
        for phase in ("starter","solution"):
            with tempfile.TemporaryDirectory(prefix="validate_") as tmp:
                work=Path(tmp)
                shutil.copytree(w/"repo",work/"repo",symlinks=True)
                if phase=="solution":
                    shutil.copytree(w/"solution",work/"repo",symlinks=True,dirs_exist_ok=True)
                with (logs/f"{task}.{phase}.log").open("wb") as log:
                    cmd=study.sandbox(assets,work,cpus,task,grade=True)
                    rc=subprocess.run(cmd+["bash",f"/study/{task}/check.sh","/work/repo"],
                                      stdout=log,stderr=subprocess.STDOUT,timeout=2400).returncode
                with (logs/"checks.txt").open("a") as f:
                    print(task,phase,rc,file=f)
                print(task,phase,rc,flush=True)
                if (rc==0)!=(phase=="solution") or rc in (126,127) or rc<0:
                    raise RuntimeError(f"preflight failed {task} {phase}")
    (logs/"validated").touch()
    (output/"logs"/"validation.id").write_text(job+"\n")


if __name__=="__main__":
    main()
