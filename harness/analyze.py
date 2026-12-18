#!/usr/bin/env python3
"""Audit a study and export raw data and paired summaries with python3 harness/analyze.py ROOT.

Historical traces remain visible in the detail files. Ungraded replays and
incomplete, inconsistent or duplicated attempts never enter paired summaries.
Analysis reads saved logs only, so the saved Git worktrees can stay on the cluster.
"""
import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
import re
from statistics import mean
import sys

if __package__:
    from . import analysis_metrics as metrics
    from . import experiment
else:
    import analysis_metrics as metrics
    import experiment


IDS = "stage platform level task run cores rep record_rep".split()
HARDWARE = ("host affinity_cpus allocated_cpus shared_allocation slurm_cpus cpu_quota memory_limit_bytes cpu_model "
            "physical_cores sockets numa_nodes threads_per_core source_revision "
            "python kernel machine slurm_job_id").split()
WORKER = "worker_wall worker_cpu worker_cpu_pct worker_cpu_source".split()
QUALITY = "valid eligible reason timeouts sample_status trace replay_candidate study_id protocol prompt_sha256".split()
USAGE = "active_cpus util_pct allocated_cpu_s".split()
RECORD = ("run task cores status check steps total_wall llm_wall tool_wall tool_cpu "
          "prompt_tokens completion_tokens max_rss_kb model temperature mean_ttft "
          "tool_share_pct llm_share_pct").split()
REPLAY = ("run task cores rep tool_wall_total tool_cpu estimated_total status check rc_mismatches "
          "model temperature").split()
CALL = ("step cmd category wall cpu cpu_user cpu_system maxrss_kb rc rc_recorded "
        "timed_out valid trace").split()
SAMPLE = "ts elapsed_s interval_s cpu_s cpu_cores cpu_pct phase step source valid trace".split()
MANIFEST = "status check model temperature expected".split()
RUN_PATTERN = re.compile(r"(?P<task>c\d+_t\d+)__rec_c(?P<cores>\d+)_r(?P<rep>\d+)(?:_.*)?$")
REPLAY_PATTERN = re.compile(r"(?P<run>.+)__c(?P<cores>\d+)(?:_.*)?$")


def json_lines(path, issues):
    """An unfinished last line must not abort the audit or silently look complete."""
    try:
        with path.open("rb") as f:
            for i, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                    if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                        raise ValueError()
                    yield event
                except (ValueError, UnicodeError):
                    issues.append("malformed_line_%d" % i)
    except OSError:
        issues.append("missing_or_unreadable")


def number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def integer(value, default=-1):
    if type(value) is int or (isinstance(value, str) and value.isdigit()):
        return int(value)
    return default


def measured(event, field, issues):
    value = event.get(field)
    if number(value) and value >= 0:
        return value
    issues.append("invalid_" + field)
    return 0


def timeout(tool):
    return bool(tool.get("timed_out", tool.get("rc") in (-9, 124)))


def one(events, kind, issues):
    matches = [e for e in events if e["type"] == kind]
    if len(matches) != 1:
        issues.append(("missing_" if not matches else "duplicate_") + kind)
    return matches[0] if matches else {}


def identity(path, root, events, meta, run, platform, rep, cores, issues):
    task = run.split("__")[0]
    stated = meta.get("task_id")
    if not stated and isinstance(meta.get("task"), str):
        task_path = Path(meta["task"])
        stated = task_path.parent.name if task_path.name == "task.md" else task_path.name
    if task not in metrics.TASKS or (stated and stated != task):
        issues.append("task_mismatch")
    if any(e.get("run_id") != run for e in events):
        issues.append("run_id_mismatch")
    if any(e.get("rep") is not None and integer(e["rep"]) != rep for e in events):
        issues.append("rep_mismatch")
    if any(integer(e[key]) != cores for e in events for key in
           ("cores", "affinity", "allocated_cpus") if e.get(key) is not None):
        issues.append("cpu_mismatch")
    # Co-scheduled workers inherit a larger SLURM_CPUS_PER_TASK from the parent.
    for e in events:
        if e.get("slurm_cpus") is not None:
            allocation = integer(e["slurm_cpus"])
            if allocation < cores or (allocation > cores and not meta.get("shared_allocation")):
                issues.append("cpu_mismatch")
                break
    affinity = meta.get("affinity_cpus")
    if affinity and (not isinstance(affinity, list) or len(affinity) != cores or
                     len({integer(c) for c in affinity}) != cores):
        issues.append("affinity_mismatch")
    quota = meta.get("cpu_quota")
    if number(quota) and quota < cores:
        issues.append("cpu_quota_below_allocation")
    hardware = {key: meta.get(key) for key in HARDWARE}
    for section in ("topology", "provenance"):
        if isinstance(meta.get(section), dict):
            hardware.update({k: v for k, v in meta[section].items() if k in HARDWARE})
    return dict(platform=platform, task=task, level=task.split("_")[0], run=run,
                cores=cores, rep=rep, trace=str(path.relative_to(root)), **hardware)


def tool_stats(row, tools, end, issues):
    wall = sum(measured(t, "wall", issues) for t in tools)
    cpu = sum(measured(t, "cpu", issues) for t in tools)
    steps = [integer(t.get("step")) for t in tools]
    if steps != sorted(set(steps)) or any(step < 1 for step in steps):
        issues.append("invalid_tool_steps")
    if any(type(t.get("rc")) is not int for t in tools):
        issues.append("invalid_rc")
    row.update(tool_wall=wall, tool_cpu=cpu, timeouts=sum(map(timeout, tools)), _tools=tools,
               **metrics.utilization(cpu, wall, row["cores"]))
    for key in WORKER:
        value = end.get(key)
        if key != "worker_cpu_source" and value is not None and (not number(value) or value < 0):
            issues.append("invalid_" + key)
            value = None
        row[key] = value
    row["status"] = end.get("status")


def finish(row, issues):
    row["valid"] = int(not issues)
    row["eligible"] = int(not issues and row["check"] == "pass" and not row["timeouts"]
                          and row["tool_wall"] > 0)
    if row["stage"] == "record" and not row["eligible"]:
        if row["timeouts"]:
            issues.append("record_timeout")
        if not row["tool_wall"]:
            issues.append("no_tool_time")
        if row["check"] == "fail":
            issues.append("failed_grade")
    if row["stage"] == "record":
        row["replay_candidate"] = int(row["valid"] and not row["timeouts"] and row["tool_wall"] > 0)
    row["reason"] = ",".join(dict.fromkeys(issues))
    return row


def record(root, folder, default_platform, campaign=None):
    issues = []
    path = folder / "trace.jsonl"
    events = list(json_lines(path, issues))
    meta, end = one(events, "meta", issues), one(events, "end", issues)
    if events and (events[0] is not meta or events[-1] is not end):
        issues.append("event_order")
    match = RUN_PATTERN.fullmatch(folder.name)
    rep = integer(match["rep"] if match else meta.get("rep"))
    cores = integer(meta.get("affinity", meta.get("cores")))
    if cores != metrics.RECORD_CPUS or (match and int(match["cores"]) != cores):
        issues.append("wrong_record_cpus")
    if rep not in metrics.RECORD_REPS:
        issues.append("unexpected_record_rep")
    platform = str(meta.get("platform") or default_platform)
    row = identity(path, root, events, meta, folder.name, platform, rep, cores, issues)
    row["_git_init"]=meta.get("git_init")
    if campaign:
        for key in ("study_id","protocol","prompt_sha256"):
            row[key]=campaign[key]
            if campaign["protocol"] in ("v2","v3","v4") and meta.get(key)!=campaign[key]:
                issues.append("condition_mismatch")
        if (meta.get("model")!=campaign["model"] or any(
                meta.get(k)!=campaign[k] for k in ("temperature","max_tokens","max_steps","tool_timeout"))):
            issues.append("setting_mismatch")
    llm = [e for e in events if e["type"] == "llm"]
    tools = [e for e in events if e["type"] == "tool"]
    tool_stats(row, tools, end, issues)
    if not llm or [e.get("step") for e in llm] != list(range(1, len(llm) + 1)):
        issues.append("invalid_llm_steps")
    if any(integer(t.get("step")) > len(llm) for t in tools):
        issues.append("unexpected_tool_step")
    if any(not isinstance(t.get("cmd"), str) for t in tools):
        issues.append("missing_command")
    if row["status"] not in ("complete", "max_steps"):
        issues.append("incomplete_record")
    try:
        grade = (folder / "check.txt").read_text().strip()
    except (OSError, UnicodeError):
        grade = ""
    if grade not in ("pass", "fail"):
        issues.append("missing_grade")
    total = measured(end, "total_wall", issues)
    llm_wall = sum(measured(e, "wall", issues) for e in llm)
    if total <= 0 or total + 1e-6 < llm_wall + row["tool_wall"]:
        issues.append("inconsistent_duration")
    ttft = [e["ttft"] for e in llm if number(e.get("ttft"))]
    row.update(stage="record", record_rep=rep, check=grade, steps=len(llm),
               model=meta.get("model"), temperature=meta.get("temperature"),
               total_wall=total, llm_wall=llm_wall, mean_ttft=mean(ttft) if ttft else None,
               tool_share_pct=metrics.ratio(100 * row["tool_wall"], total),
               llm_share_pct=metrics.ratio(100 * llm_wall, total),
               max_rss_kb=max((integer(e.get("maxrss_kb"), 0) for e in tools), default=0))
    for name in ("prompt_tokens", "completion_tokens"):
        row[name] = sum(integer(e.get(name), 0) for e in llm)
    return finish(row, issues)


def replay(root, path, records, default_platform, campaign=None):
    """Audit each repetition independently, including interrupted or legacy files."""
    failures = []
    groups = defaultdict(list)
    for event in json_lines(path, failures):
        groups[integer(event.get("rep"))].append(event)
    if not groups:
        groups[-1] = []
    match = REPLAY_PATTERN.fullmatch(path.stem)
    for rep, events in groups.items():
        issues = failures.copy()
        meta = one(events, "replay_meta", issues)
        end = one(events, "replay_end", issues)
        first = events[0] if events else {}
        if first is not meta or (events and events[-1] is not end):
            issues.append("event_order")
        run = match["run"] if match else str(first.get("run_id") or "")
        rec = records.get(run, {})
        platform = str(meta.get("platform") or rec.get("platform") or default_platform)
        if not rec.get("replay_candidate" if campaign else "eligible") or rec.get("platform") != platform:
            issues.append("ineligible_source")
        cores = integer(first.get("cores", first.get("affinity")))
        if cores not in metrics.CPUS or (match and int(match["cores"]) != cores):
            issues.append("wrong_replay_cpus")
        if rep not in metrics.REPLAY_REPS:
            issues.append("unexpected_replay_rep")
        row = identity(path, root, events, meta or first, run, platform, rep, cores, issues)
        tools = [e for e in events if e["type"] == "replay_tool"]
        tool_stats(row, tools, end, issues)
        grade = end.get("check")
        if row["status"] != "complete":
            issues.append("incomplete_replay")
        if campaign:
            for key in ("study_id","protocol","prompt_sha256"):
                row[key]=campaign[key]
                if meta.get(key)!=campaign[key]:
                    issues.append("condition_mismatch")
            if not meta.get("git_init") or meta["git_init"]!=rec.get("_git_init"):
                issues.append("wrong_git_start")
            if type(end.get("check_rc")) is not int or grade not in ("pass","fail"):
                issues.append("unverified")
            if grade!=rec.get("check") or end.get("grade_match") is not True:
                issues.append("grade_mismatch")
            if end.get("source_match") is not True:
                issues.append("source_mismatch")
        elif grade != "pass" or end.get("check_rc") not in (None, 0):
            issues.append("unverified" if not grade else "failed_grade")
        if row["timeouts"] or end.get("timeouts"):
            issues.append("replay_timeout")
        if not row["tool_wall"] or not math.isclose(
                measured(end, "tool_wall_total", issues), row["tool_wall"], abs_tol=1e-6):
            issues.append("inconsistent_duration")
        source = rec.get("_tools", [])
        if (meta.get("tool_count", len(tools)) != len(tools) or
                [t.get("step") for t in tools] != [t.get("step") for t in source]):
            issues.append("tool_sequence_mismatch")
        mismatches = 0
        for t, original in zip(tools, source):
            if campaign and t.get("cmd_sha256")!=experiment.digest(original.get("cmd") or ""):
                issues.append("command_mismatch")
            if t.get("cmd", original.get("cmd")) != original.get("cmd"):
                issues.append("command_mismatch")
            t["cmd"] = original.get("cmd")
            if t.get("rc") != original.get("rc") or t.get("rc_recorded") != original.get("rc"):
                mismatches += 1
        if mismatches or end.get("rc_mismatches") or any(t.get("rc_mismatch") for t in tools):
            issues.append("rc_mismatch")
        row.update(stage="replay", check=grade, record_rep=rec.get("rep"),
                   model=rec.get("model"), temperature=rec.get("temperature"),
                   rc_mismatches=mismatches, tool_wall_total=end.get("tool_wall_total"))
        if rec.get("valid"):
            row["estimated_total"] = rec["total_wall"] - rec["tool_wall"] + row["tool_wall"]
        yield finish(row, issues)


def deduplicate(rows, fields):
    """Quarantine every ambiguous attempt rather than picking its fastest result."""
    seen = {}
    for row in rows:
        key = tuple(row[k] for k in fields)
        if key in seen:
            for duplicate in (seen[key], row):
                duplicate["valid"] = duplicate["eligible"] = 0
                if not duplicate["reason"].startswith("duplicate"):
                    duplicate["reason"] = ("duplicate," + duplicate["reason"]).rstrip(",")
        seen[key] = row
    return seen


def manifest(records, cells, default_platform, campaign=None):
    """Enumerate all expected slots and keep unexpected and duplicate attempts visible."""
    expected = {}
    platforms = {r["platform"] for r in records} or {default_platform}
    for platform in sorted(platforms):
        for task in metrics.TASKS:
            for rep in metrics.RECORD_REPS:
                if campaign and not any(s["task"]==task and s["rep"]==rep for s in campaign["slots"]):
                    continue
                key = ("record", platform, task, metrics.RECORD_CPUS, rep)
                expected[key] = dict(stage="record", platform=platform, task=task, level=task[:2],
                                     cores=metrics.RECORD_CPUS, rep=rep, record_rep=rep)
    for rec in records:
        if not rec["replay_candidate" if campaign else "eligible"]:
            continue
        for cores in metrics.CPUS:
            for rep in metrics.REPLAY_REPS:
                key = ("replay", rec["platform"], rec["run"], cores, rep)
                expected[key] = {k: rec[k] for k in ("platform", "task", "level", "run",
                                                       "record_rep", "model", "temperature")}
                expected[key].update(stage="replay", cores=cores, rep=rep)
    found = set()
    for row in records + cells:
        identifier = row["task"] if row["stage"] == "record" else row["run"]
        key = (row["stage"], row["platform"], identifier, row["cores"], row["rep"])
        found.add(key)
        status = "complete" if row["valid"] else "invalid"
        if "duplicate" in row["reason"]:
            status = "duplicate"
        elif "unverified" in row["reason"]:
            status = "unverified"
        elif campaign and row["stage"]=="replay" and row["check"]=="fail":
            status = "reproduced_failure" if row["valid"] else "invalid"
        elif row["check"] == "fail":
            status = "failed"
        yield dict(row, status=status, expected=int(key in expected))
    for key, slot in expected.items():
        if key not in found:
            yield dict(slot, status="missing", expected=1, valid=0, eligible=0, reason="no_trace")


def tool_rows(rows):
    for row in rows:
        ids = {k: row[k] for k in IDS + ["valid", "trace"]}
        for tool in row["_tools"]:
            cmd = tool.get("cmd") or ""
            usage = metrics.utilization(tool["cpu"], tool["wall"], row["cores"]) if (
                number(tool.get("cpu")) and number(tool.get("wall"))) else {}
            yield {**tool, **ids, **usage, "category": metrics.category(str(cmd)),
                   "timed_out": int(timeout(tool))}


def sample_rows(root, rows):
    """Buffer only one sidecar at a time. Keep incomplete series out of plots."""
    files = defaultdict(dict)
    for row in rows:
        row["sample_status"] = "missing"
        files[row["trace"]][row["rep"]] = row
    for trace, by_rep in files.items():
        path = root / (trace + ".samples")
        if not path.is_file():
            continue
        issues = []
        grouped = defaultdict(list)
        for sample in json_lines(path, issues):
            rep = integer(sample.get("rep"))
            if sample.get("rep") is None and len(by_rep) == 1:
                rep = next(iter(by_rep))
            row = by_rep.get(rep)
            if (not row or sample.get("type") != "cpu_sample"
                    or sample.get("run_id") != row["run"] or sample.get("cores") != row["cores"]
                    or not all(number(sample.get(k)) and sample[k] >= 0 for k in
                               ("interval_s", "elapsed_s", "cpu_s", "cpu_pct", "cpu_cores"))
                    or sample["interval_s"] == 0):
                issues.append("invalid_sample")
                continue
            grouped[rep].append(sample)
        for rep, row in by_rep.items():
            samples = grouped[rep]
            if not samples:
                continue
            elapsed = cpu = 0
            ok = not issues
            for sample in samples:
                elapsed += sample["interval_s"]
                cpu += sample["cpu_s"]
                ok &= math.isclose(elapsed, sample["elapsed_s"], abs_tol=1e-5)
            for value, expected in [(elapsed, row["worker_wall"]), (cpu, row["worker_cpu"])]:
                ok &= number(expected) and math.isclose(value, expected, abs_tol=1e-5)
            row["sample_status"] = "complete" if ok else "incomplete"
            ids = {k: row[k] for k in IDS + ["trace"]}
            for sample in samples:
                yield {**sample, **ids, "valid": int(ok and row["valid"])}


def export(root, filename, fields, rows):
    with (root / filename).open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(fields)), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def analyze(root, default_platform="legacy"):
    campaign = json.loads((root/"experiment.json").read_text()) if (root/"experiment.json").is_file() else None
    if campaign and experiment.digest((root/"prompt.txt").read_text())!=campaign["prompt_sha256"]:
        raise ValueError("prompt checksum mismatch")
    records = [record(root, folder, default_platform, campaign)
               for folder in sorted((root / "runs").glob("*")) if folder.is_dir()]
    deduplicate(records, ("platform", "task", "rep"))
    runs = {r["run"]: r for r in records}
    cells = [row for path in sorted((root / "replays").glob("*.jsonl"))
             for row in replay(root, path, runs, default_platform, campaign)]
    deduplicate(cells, ("platform", "run", "cores", "rep"))
    export(root, "cpu_samples.csv", IDS + SAMPLE, sample_rows(root, records + cells))
    export(root, "tool_calls.csv", IDS + CALL + USAGE, tool_rows(records + cells))
    extra = IDS + HARDWARE + WORKER + QUALITY + USAGE
    export(root, "record_runs.csv", RECORD + extra, records)
    export(root, "replay_cells.csv", REPLAY + extra, cells)
    audit = list(manifest(records, cells, default_platform, campaign))
    export(root, "experiment_manifest.csv", IDS + MANIFEST + HARDWARE + QUALITY, audit)
    export(root, "experiment_summary.csv", metrics.SUMMARY_FIELDS, metrics.summarize(records, cells))
    print("%d record runs, %d replay rows, %d missing slots, %d invalid attempts -> %s" %
          (len(records), len(cells), sum(r["status"] == "missing" for r in audit),
           sum(not r["valid"] for r in records + cells), root))
    return audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default="~/sweep", type=Path)
    parser.add_argument("--platform", default="legacy", help="label for missing platform metadata")
    parser.add_argument("--strict", action="store_true",
                        help="exit nonzero on missing, invalid, unverified or duplicate slots or samples")
    args = parser.parse_args()
    root = args.root.expanduser()
    if not root.is_dir():
        parser.error("study directory does not exist: %s" % root)
    audit = analyze(root, args.platform)
    if args.strict and any(not r["valid"] or not r["expected"] or
                           (r["check"] == "pass" and not r["eligible"]) or
                           r.get("sample_status") != "complete" for r in audit):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
