#!/usr/bin/env python3
"""Replay recorded shell commands at the current allocation without a model.

Each repeat starts cold, restores git_before before each tool, and optionally
grades the resulting last state. Grading is outside both worker and tool times.
"""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

if __package__:
    from . import experiment
    from .metrics import WorkerTimer, child_env, run_tool, worker_metadata
else:
    import experiment
    from metrics import WorkerTimer, child_env, run_tool, worker_metadata


STUDY_WORK = Path("/work")
STUDY_INPUT = Path("/input")
FRESH_C4_PROTOCOLS = ("v3", "v4")


def c4_modules(assets):
    """The trusted dependency tree mounted read-only by the study sandbox."""
    modules = Path(assets) / "cache/l4/node_modules"
    if (not modules.is_absolute() or modules.is_symlink() or not modules.is_dir()
            or (modules / ".vite").is_symlink()):
        raise ValueError("invalid C4 offline dependency tree")
    for name in ("vite", "vitest"):
        cli = modules / ".bin" / name
        if (not cli.is_file() or not os.access(cli, os.X_OK)
                or modules.resolve() not in cli.resolve().parents):
            raise ValueError(f"invalid C4 offline executable: {name}")
    return modules


def study_workspace(a):
    """Use only a fresh sandbox bind mount, owned and cleaned by study.py."""
    source = STUDY_INPUT / "repo"
    if (Path.cwd() != STUDY_WORK or Path(a.repo) != source
            or Path(a.trace) != STUDY_INPUT / "trace.jsonl"
            or Path(a.out) != STUDY_WORK / "replay.jsonl"):
        raise ValueError("--study-rep requires the study sandbox layout")
    if any(STUDY_WORK.iterdir()):
        raise ValueError("study workspace must be empty")
    if source.is_symlink() or (source / ".git").is_symlink() or not (source / ".git").is_dir():
        raise ValueError("study input requires a local Git directory")
    return STUDY_WORK


def restore(repo, revision, cold=False):
    if not revision or any(ch not in "0123456789abcdefABCDEF" for ch in revision):
        raise ValueError("expected a Git commit hash")
    clean = ["-fdxq", "-e", "node_modules"] if cold else ["-fdq"]
    for args in (["checkout", "-qf", revision], ["clean"] + clean):
        subprocess.run(["git"] + args, cwd=repo, check=True, env=child_env(),
                       capture_output=True)


def replay(a, out, meta, tools, run_id, rep, work, info):
    repo = os.path.join(work, "repo")
    cores = info["cores"]
    timer = WorkerTimer(a.out, run_id, rep, cores, "checkout")

    def emit(**fields):
        fields.update(run_id=run_id, rep=rep, ts=time.time(), cores=cores)
        out.write(json.dumps(fields) + "\n")

    task = meta.get("task")
    task_id = meta.get("task_id") or (Path(task).parent.name if task else run_id.split("__")[0])
    cohort = experiment.metadata()
    fresh_c4 = cohort.get("protocol") in FRESH_C4_PROTOCOLS and task_id.startswith("c4_")
    evidence = {}
    emit(type="replay_meta", task=task, task_id=task_id, tool_count=len(tools), **cohort,
         git_init=meta.get("git_init"), tool_timeout=a.tool_timeout,
         check_script=a.check_script, **info)
    total, mismatches, timeouts = 0.0, 0, 0
    check, check_rc, status, error = None, None, "error", None
    try:
        # The saved workspace is the *final* one. npm can have replaced or
        # removed its ignored link. Omit that entry for a fresh C4 start.
        def omit_modules(folder, names):
            return {"node_modules"} if Path(folder) == Path(a.repo) else set()
        shutil.copytree(a.repo, repo, symlinks=True, ignore=omit_modules if fresh_c4 else None)
        if a.study_rep is not None:
            # Preserve ordinary source links (notably node_modules) but never
            # let Git follow linked metadata outside the private copy.
            git = Path(repo) / ".git"
            if git.is_symlink() or any(p.is_symlink() for p in git.rglob("*")):
                raise ValueError("linked Git metadata in study input")
        if meta.get("git_init"):
            # Cold start. Keep shared dependency caches and linked node_modules.
            restore(repo, meta["git_init"], cold=True)
        if fresh_c4:
            if not meta.get("git_init") or meta.get("protocol") != cohort["protocol"]:
                raise ValueError(f"C4 replay requires an initial {cohort['protocol']} Git snapshot")
            # Recreate the original link exactly once, outside timed sections.
            # A tracked conflict fails here. Later commands can still change it.
            (Path(repo) / "node_modules").symlink_to(c4_modules(os.environ["SWEEP"]))
            evidence["c4_dependencies"] = "starter-link"
        with timer:
            for event in tools:
                step = event["step"]
                timer.mark("checkout", step)
                restore(repo, event["git_before"])
                timer.mark("tool", step)
                fields, _ = run_tool(event["cmd"], repo, a.tool_timeout)
                total += fields["wall"]
                mismatch = fields["rc"] != event["rc"]
                mismatches += int(mismatch)
                timeouts += int(fields["timed_out"])
                emit(type="replay_tool", step=step, slurm_cpus=info["slurm_cpus"],
                     cmd_sha256=experiment.digest(event["cmd"]),
                     host=info["host"], rc_recorded=event["rc"], rc_mismatch=mismatch,
                     recorded_wall=event["wall"], **fields)
        if a.check_script and cohort:
            evidence.update(experiment.compare_sources(repo, tools[-1]["git_after"]))
            grade=subprocess.run(["bash",a.check_script,repo],env=child_env(),
                                 stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            check_rc=grade.returncode
            check="pass" if check_rc==0 else "fail"
            output=grade.stdout.decode(errors="replace")
            print(output,flush=True)
            original=(STUDY_INPUT/"check.txt").read_text().strip()
            before=experiment.grade_signature((STUDY_INPUT/"check.log").read_text(errors="replace"))
            after=experiment.grade_signature(output)
            reference=STUDY_INPUT/"grade.json"
            ref_rc=json.loads(reference.read_text())["rc"] if reference.exists() else None
            evidence.update(record_signature=before, replay_signature=after,
                            grade_match=(check==original and after!="infrastructure-error" and
                                         (ref_rc is None or ref_rc==check_rc) and
                                         (check=="pass" or before==after)))
        elif a.check_script:
            check_rc = subprocess.run(["bash", a.check_script, repo], env=child_env()).returncode
            check = "pass" if check_rc == 0 else "fail"
        status = "complete"
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        emit(type="replay_end", status=status, error=error, tool_wall_total=total,
             rc_mismatches=mismatches, timeouts=timeouts, check=check, check_rc=check_rc,
             **evidence, **timer.summary)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trace", required=True, help="recorded trace.jsonl")
    ap.add_argument("--repo", required=True, help="saved repo dir from the record run")
    ap.add_argument("--out", required=True, help="output JSONL")
    repeats = ap.add_mutually_exclusive_group()
    repeats.add_argument("--reps", type=int, default=1, help="replays of the whole trace")
    repeats.add_argument("--study-rep", type=int, choices=range(3),
                         help="one repetition in a fresh study.py sandbox at /work/repo")
    ap.add_argument("--tool-timeout", type=int, default=600)
    ap.add_argument("--check-script", help="absolute path to check.sh, run after each timed repeat")
    a = ap.parse_args()
    if a.check_script and not (os.path.isabs(a.check_script) and os.path.isfile(a.check_script)):
        ap.error("--check-script must name an existing file using an absolute path")
    work = study_workspace(a) if a.study_rep is not None else None
    with open(a.trace) as f:
        events = [json.loads(line) for line in f if line.strip()]
    run_id = events[0]["run_id"]
    tools = [e for e in events if e["type"] == "tool"]
    meta = next((e for e in events if e["type"] == "meta"), {})
    info = worker_metadata()
    with open(a.out, "x" if work else "a", buffering=1) as out:
        if work:
            replay(a, out, meta, tools, run_id, a.study_rep, work, info)
        else:
            for rep in range(a.reps):
                with tempfile.TemporaryDirectory(prefix="replay_", dir=os.environ.get("TMPDIR")) as tmp:
                    replay(a, out, meta, tools, run_id, rep, tmp, info)
    print("replayed %d tool calls x %d reps at %d cores" % (len(tools), a.reps, info["cores"]))


if __name__ == "__main__":
    main()
