#!/usr/bin/env python3
"""Independently verify an exported Betty v1/v2 campaign or v3/v4 web app study.

Run after analysis with ROOT --baseline results/betty-final [--complete].
Exit 1 signals structural inconsistencies or incomplete requested coverage. A completed
measurement that disagrees with the source is counted and excluded from valid repeats.
"""
import argparse
import ast
from collections import Counter
import csv
import hashlib
import itertools
import json
import math
from pathlib import Path
import re
import sys

SIZES = (1, 2, 4, 8, 16, 32, 64)
MODEL = "Qwen/Qwen3-Coder-30B-A3B-Instruct"
REVISION = "b2cff646eb4bb1d68355c01b18ae02e7cf42d120"
# Hash of the exact system message in the archived baseline agent.
ORIGINAL = "cea09c390aab69290073d0ecb853e80d18026bb659a89790cb780fef09946666"
BLOCK = re.compile(r"\x60{3}(?:bash|sh)\s*\n(.*?)\x60{3}", re.S)
# Match all delimiter-like lines, including malformed fences. A bad fence
# invalidates the entire reply, even if earlier blocks appear well formed.
V3_FENCE = re.compile(r"^(?:[^\n]*\x60{3}|[ \t]*~~~)[^\n]*$", re.M)
V4_CHECK = "npx vitest run && npm run build"
V4_FINISH = re.compile(r"""echo[ \t]+(?:TASK_COMPLETE|'TASK_COMPLETE'|"TASK_COMPLETE")""")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as stream:
        yield from csv.DictReader(stream)


def events(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def close(a, b):
    return math.isclose(a, b, abs_tol=1e-6, rel_tol=1e-9)


def measured(x):
    return type(x) in (int, float) and math.isfinite(x) and x >= 0


def replayable(tools):
    return sum(t["wall"] for t in tools) > 0 and not any(t["timed_out"] for t in tools)


class Snapshot:
    """Check raw input integrity before interpreting exported metadata or results."""

    def __init__(self, root):
        self.root = root.resolve()
        self.hashes = {}
        for line in (self.root / "SHA256SUMS").read_text().splitlines():
            sha, name = line.split("  ", 1)
            path = self.root / name
            require(name not in self.hashes and path.is_relative_to(self.root)
                    and not Path(name).is_absolute() and ".." not in Path(name).parts
                    and path.resolve() == path and path.is_file(), f"Unsafe or duplicate file {name}")
            require(digest(path) == sha, f"Checksum mismatch for {name}")
            self.hashes[name] = sha
        self.export = json.loads(self.file("export.json").read_text())
        require(self.export["platform"] == "betty" and
                self.export["remote_file_count"] + 2 == len(self.hashes), "Invalid export inventory")
        self.model = json.loads(self.file("model-verification.json").read_text())
        require(self.model["dtype"] == "bfloat16" and self.model["revision"] == REVISION
                and self.model["repository"] == MODEL, "Unexpected model or precision")
        self.source = self.file("source-revision.txt").read_text().strip()
        require(bool(self.source), "Missing source revision")
        self.jobs = {}
        for job in read_csv(self.file("slurm_accounting.csv")):
            # Unallocated array slots share the umbrella JobIDRaw until dispatch.
            if job["CountInTotals"] == "1" and job["AllocCPUS"] != "0":
                key = job["JobIDRaw"]
                require(key not in self.jobs, f"Duplicate raw Slurm ID {key}")
                self.jobs[key] = job

    def file(self, name):
        require(name in self.hashes, f"Missing checksum for {name}")
        return self.root / name

    def baseline_failures(self):
        """Recompute the v1 cohort from raw grades, ignoring prior eligibility flags."""
        slots = {}
        for folder in (self.root / "runs").iterdir():
            prefix = f"runs/{folder.name}/"
            rows = events(self.file(prefix + "trace.jsonl"))
            grade = self.file(prefix + "check.txt").read_text().strip()
            tools = [e for e in rows if e["type"] == "tool"]
            key = rows[0]["task_id"], rows[0]["rep"]
            require(key not in slots and grade in ("pass", "fail"), f"Bad baseline slot {key}")
            slots[key] = grade == "fail" and replayable(tools)
        require(set(slots) == planned_slots((1, 2, 3, 4)), "Incomplete baseline schedule")
        failed = {k for k, take in slots.items() if take}
        require(len(failed) == 26, "Expected 26 replayable historical failures")
        return failed


def planned_slots(levels):
    return {(f"c{level}_t{task:02d}", rep)
            for level in levels for task in range(1, 6) for rep in range(1, 4)}


def v3_blocks(text):
    """Independently recover the v3 shell blocks from paired delimiter offsets."""
    text = text.replace("\r\n", "\n")
    if "\r" in text or "\0" in text:
        return []
    markers = list(V3_FENCE.finditer(text))
    if len(markers) % 2:
        return []
    blocks = []
    for start, stop in zip(markers[::2], markers[1::2]):
        if (start.group().strip(" \t") not in ("\x60\x60\x60bash", "\x60\x60\x60sh")
                or stop.group().strip(" \t") != "\x60\x60\x60"):
            return []
        command = text[start.end():stop.start()].strip()
        if not command:
            return []
        blocks.append(command)
    if len(blocks) > 1 and "echo TASK_COMPLETE" in blocks:
        return []
    return blocks


def v4_blocks(text):
    """Apply the fence rules only through the first block, ignoring the entire tail."""
    text = text.replace("\r\n", "\n")
    markers = list(itertools.islice(V3_FENCE.finditer(text), 2))
    if len(markers) != 2:
        return []
    prefix = text[:markers[1].end()]
    return [] if "\r" in prefix else v3_blocks(prefix)


def check_v4_feedback(action, label):
    """Check bounded output and, when fully retained, the decoded output digest."""
    output, sha = action.get("verification_output"), action.get("verification_sha256")
    if action["cmd"] != V4_CHECK:
        require("verification_output" not in action and "verification_sha256" not in action,
                f"Unexpected verification evidence {label}")
        return
    length = action.get("out_len")
    require(type(length) is int and length >= 0 and isinstance(output, str)
            and isinstance(sha, str) and re.fullmatch("[a-f0-9]{64}", sha),
            f"Missing verification evidence {label}")
    if length <= 10_000:
        require(length == len(output) and hashlib.sha256(output.encode()).hexdigest() == sha,
                f"Verification output mismatch {label}")
    else:
        require(len(output) == 10_000 + len("\n...[truncated]...\n")
                and output[5000:-5000] == "\n...[truncated]...\n",
                f"Verification truncation mismatch {label}")


def check_c4_prompt(prompt, protocol):
    """Check the distributed prompt when source accompanies the verifier.

    Inspect the literal without importing or running any campaign code.
    A standalone copy can still verify the sealed prompt and all trace hashes.
    """
    source = Path(__file__).resolve().parents[1] / "harness" / "experiment.py"
    if source.is_file():
        constants = [ast.literal_eval(node.value) for node in ast.parse(source.read_text()).body
                     if isinstance(node, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == protocol.upper() for t in node.targets)]
        require(constants == [prompt], f"Unexpected {protocol} system prompt")


def check_record(rows, run, slot):
    meta, end = rows[0], rows[-1]
    require(meta["type"] == "meta" and end["type"] == "end" and meta["cores"] == 8 and
            meta["model"] == MODEL and meta["temperature"] == 0.7 and meta["max_steps"] == 40
            and meta["max_tokens"] == 4096 and meta["tool_timeout"] == 600, f"Record protocol {run}")
    task, rep = slot
    protocol = meta.get("protocol")
    c4 = protocol in ("v3", "v4")
    if c4:
        require(task.startswith("c4_"), f"Unexpected {protocol} task {task}")
    verified = False
    require(run == f"{task}__rec_c8_r{rep}_j{meta['provenance']['slurm_job_id']}", f"Record ID {run}")
    require(4 <= len(rows) <= 82 and len(rows) % 2 == 0, f"Unpaired steps {run}")
    head = meta["git_init"]
    require(re.fullmatch("[a-f0-9]{40}", head), f"Bad initial revision {run}")
    tools, total = [], 0.0
    for step, (llm, action) in enumerate(zip(rows[1:-1:2], rows[2:-1:2]), 1):
        require(llm["type"] == "llm" and llm["step"] == action["step"] == step
                and measured(llm["wall"]), f"Model step {run} {step}")
        total += llm["wall"]
        if protocol == "v4":
            blocks = v4_blocks(llm["output"])
        elif protocol == "v3":
            blocks = v3_blocks(llm["output"])
        else:
            blocks = BLOCK.findall(llm["output"])
        cmd = blocks[0].strip() if blocks else ""
        finish = bool(V4_FINISH.fullmatch(cmd)) if protocol == "v4" else cmd == "echo TASK_COMPLETE"
        if protocol == "v4" and finish and not verified:
            require(action["type"] == "format_error" and action["n_blocks"] == 0
                    and action.get("reason") == "verification_required",
                    f"Unverified completion {run} {step}")
        elif not blocks or (not c4 and len(blocks) != 1):
            require(action["type"] == "format_error" and action["n_blocks"] == len(blocks),
                    f"Bad format event {run} {step}")
            if protocol == "v4":
                require("reason" not in action, f"Unexpected rejection reason {run} {step}")
        elif finish:
            require(action["type"] == "done" and action is rows[-2], f"Bad completion {run}")
        else:
            if c4:
                require(type(action.get("n_blocks")) is int and action["n_blocks"] == len(blocks),
                        f"Shell block count mismatch {run} {step}")
            command = cmd if len(blocks) == 1 else "set -e\n" + "\n".join(blocks)
            require(action["type"] == "tool" and action["cmd"] == command
                    and action["git_before"] == head and re.fullmatch("[a-f0-9]{40}", action["git_after"]),
                    f"Command or Git chain mismatch {run} {step}")
            if protocol == "v4":
                check_v4_feedback(action, f"{run} {step}")
                verified = cmd == V4_CHECK and action["rc"] == 0 and not action["timed_out"]
            head = action["git_after"]
            tools.append(action)
            total += action["wall"]
    done = rows[-2]["type"] == "done"
    require(end["status"] == ("complete" if done else "max_steps") and (done or len(rows) == 82)
            and end["total_wall"] + 1e-6 >= total and close(end["total_wall"], end["worker_wall"]),
            f"Record timing or termination {run}")
    return tools


def check_replay(rows, record, label):
    meta, end = rows[0], rows[-1]
    original, grade, source = record
    if original.get("protocol") in ("v3", "v4"):
        require(end.get("c4_dependencies") == "starter-link",
                f"Missing C4 starter dependency receipt {label}")
    tools = rows[1:-1]
    require(meta["type"] == "replay_meta" and end["type"] == "replay_end"
            and end["status"] == "complete" and not end.get("error")
            and meta["task_id"] == original["task_id"] and meta["git_init"] == original["git_init"]
            and meta["tool_timeout"] == original["tool_timeout"]
            and len(tools) == len(source) == meta["tool_count"], f"Replay source {label}")
    mismatches = 0
    for tool, old in zip(tools, source):
        sha = hashlib.sha256(old["cmd"].encode()).hexdigest()
        require(tool["type"] == "replay_tool" and tool["step"] == old["step"]
                and tool["cmd_sha256"] == sha and tool.get("cmd", old["cmd"]) == old["cmd"]
                and tool["recorded_wall"] == old["wall"] and tool["rc_recorded"] == old["rc"]
                and tool["rc_mismatch"] is (tool["rc"] != old["rc"]),
                f"Command, step or recorded return code mismatch {label} step {old['step']}")
        mismatches += int(tool["rc_mismatch"])
    timeouts = sum(t["timed_out"] for t in tools)
    wall = sum(t["wall"] for t in tools)
    rc = end["check_rc"]
    require(type(rc) is int and 0 <= rc and rc not in (126, 127)
            and end["check"] == ("pass" if rc == 0 else "fail")
            and all(type(end[k]) is bool for k in ("source_match", "grade_match"))
            and end["rc_mismatches"] == mismatches and end["timeouts"] == timeouts
            and wall > 0 and close(end["tool_wall_total"], wall), f"Replay outcome {label}")
    reasons = []
    if grade != end["check"] or not end["grade_match"]:
        reasons.append("grade_mismatch")
    if not end["source_match"]:
        reasons.append("source_mismatch")
    if mismatches:
        reasons.append("rc_mismatch")
    if timeouts:
        reasons.append("timeout")
    return tools, reasons


def check_worker(snapshot, plan, rows, samples, tools, rep, complete):
    meta, end = rows[0], rows[-1]
    run, n = meta["run_id"], meta["cores"]
    label = f"{run} {n} CPUs rep {rep}"
    if plan is not None:
        require(all(meta[k] == plan[k] for k in ("study_id", "protocol", "prompt_sha256")),
                f"Study provenance {label}")
    info = meta["provenance"]
    job = snapshot.jobs[info["slurm_job_id"]]
    require(meta["platform"] == "betty" and info["source_revision"] == snapshot.source
            and meta["slurm_cpus"] == job["AllocCPUS"]
            and int(job["AllocCPUS"]) == (16 if meta["type"] == "meta" else n)
            and (not complete or job["State"] == "COMPLETED"), f"Slurm provenance {label}")
    require(meta["affinity"] == meta["allocated_cpus"] == meta["topology"]["physical_cores"]
            == len(set(meta["affinity_cpus"])) == len(meta["affinity_cpus"]) == n
            and (meta["cpu_quota"] is None or meta["cpu_quota"] >= n), f"CPU allocation {label}")
    require(meta["rep"] == rep and all(e["run_id"] == run and e.get("cores", n) == n
            and e.get("rep", rep) == rep for e in rows), f"Event identity {label}")
    for t in tools:
        require(type(t["rc"]) is int and type(t["timed_out"]) is bool
                and all(measured(t[k]) for k in ("wall", "cpu_user", "cpu_system", "cpu"))
                and close(t["cpu_user"] + t["cpu_system"], t["cpu"]), f"Tool CPU or RC {label}")
    elapsed, cpu = 0.0, 0.0
    for s in samples:
        require(s["type"] == "cpu_sample" and (s["run_id"], s["cores"], s["rep"]) == (run, n, rep)
                and s["source"] == end["worker_cpu_source"]
                and all(measured(s[k]) for k in ("interval_s", "cpu_s", "elapsed_s", "cpu_cores", "cpu_pct"))
                and s["interval_s"] > 0, f"Invalid CPU sample {label}")
        elapsed += s["interval_s"]
        cpu += s["cpu_s"]
        require(close(elapsed, s["elapsed_s"]) and close(s["cpu_s"] / s["interval_s"], s["cpu_cores"])
                and close(100 * s["cpu_cores"] / n, s["cpu_pct"]), f"Sample arithmetic {label}")
    require(elapsed > 0 and close(elapsed, end["worker_wall"]) and close(cpu, end["worker_cpu"])
            and close(100 * cpu / elapsed / n, end["worker_cpu_pct"])
            and elapsed + 1e-6 >= sum(t["wall"] for t in tools), f"Worker totals {label}")


def by_rep(rows):
    parts = [(rep, list(group)) for rep, group in itertools.groupby(rows, key=lambda e: e["rep"])]
    require([r for r, _ in parts] == [0, 1, 2], "Expected three ordered repetitions")
    return dict(parts)


class Tables:
    """Rebuild measurement identities and values for comparison with analysis CSVs."""

    def __init__(self, plan):
        self.condition = {k: plan[k] for k in ("study_id", "protocol", "prompt_sha256")}
        self.records, self.replays = {}, {}
        self.calls, self.samples = Counter(), Counter()

    def add(self, trace, rows, tools, samples, grade, valid, commands):
        first, last = rows[0], rows[-1]
        live = first["type"] == "meta"
        run, n, rep = first["run_id"], first["cores"], first["rep"]
        key = (run, n, rep)
        table = self.records if live else self.replays
        require(key not in table, f"Duplicate measurement {key}")
        expected = dict(**self.condition, check=grade, valid=int(valid), trace=trace, sample_status="complete",
                        task=first["task_id"], platform=first["platform"],
                        slurm_job_id=first["provenance"]["slurm_job_id"],
                        tool_cpu=sum(t["cpu"] for t in tools), worker_wall=last["worker_wall"],
                        worker_cpu=last["worker_cpu"], worker_cpu_pct=last["worker_cpu_pct"])
        wall = sum(t["wall"] for t in tools)
        if live:
            expected.update(tool_wall=wall, replay_candidate=int(replayable(tools)),
                            eligible=int(grade == "pass" and replayable(tools)))
        else:
            expected.update(tool_wall_total=wall, rc_mismatches=last["rc_mismatches"])
        table[key] = expected
        for t, cmd in zip(tools, commands):
            self.calls[trace, rep, t["step"], cmd["cmd"], t["rc"], t["wall"], t["cpu"]] += 1
        for s in samples:
            self.samples[trace, rep, s["elapsed_s"], s["interval_s"], s["cpu_s"], s["cpu_pct"]] += 1

    def reconcile(self, root):
        for filename, table in (("record_runs.csv", self.records), ("replay_cells.csv", self.replays)):
            keys = set()
            for row in read_csv(root / filename):
                key = row["run"], int(row["cores"]), int(row["rep"])
                require(key in table and key not in keys, f"Unexpected or duplicate row in {filename} {key}")
                keys.add(key)
                for field, value in table[key].items():
                    actual = row[field]
                    require(close(float(actual), value) if type(value) is float else actual == str(value),
                            f"{filename} {field} mismatch {key}")
            require(keys == table.keys(), f"Missing rows in {filename}")
        calls = Counter((r["trace"], int(r["rep"]), int(r["step"]), r["cmd"], int(r["rc"]),
                         float(r["wall"]), float(r["cpu"])) for r in read_csv(root / "tool_calls.csv"))
        require(calls == self.calls, "tool_calls.csv differs from recorded commands or timing")
        samples = Counter((r["trace"], int(r["rep"]), float(r["elapsed_s"]), float(r["interval_s"]),
                           float(r["cpu_s"]), float(r["cpu_pct"])) for r in read_csv(root / "cpu_samples.csv"))
        require(samples == self.samples, "cpu_samples.csv differs from raw samples")


def verify(root, baseline, complete=False):
    """Return a summary, separating scientific nonmatches from absent or corrupt data."""
    original, study = Snapshot(baseline), Snapshot(root)
    plan = json.loads(study.file("experiment.json").read_text())
    require(plan["study_id"] == study.export["study_id"] and plan["protocol"] in ("v1", "v2", "v3", "v4"),
            "Study identity mismatch")
    historical = plan["protocol"] == "v1"
    c4 = plan["protocol"] in ("v3", "v4")
    require(digest(study.file("prompt.txt")) == plan["prompt_sha256"]
            and (plan["prompt_sha256"] == ORIGINAL) == historical, "Prompt hash or protocol mismatch")
    if c4:
        check_c4_prompt(study.file("prompt.txt").read_text(), plan["protocol"])
    require(study.model == original.model, "Model receipt differs from baseline")
    fixed = dict(model=MODEL, revision=REVISION, dtype="bfloat16", temperature=0.7, max_steps=40,
                 max_tokens=4096, tool_timeout=600, record_cpus=8, sizes=list(SIZES), repetitions=3)
    require(all(plan[k] == v for k, v in fixed.items()), "Experiment settings mismatch")
    failures = original.baseline_failures()
    planned = failures if historical else planned_slots((4,) if c4 else (3, 4))
    slots = [(slot["task"], slot["rep"]) for slot in plan["slots"]]
    require(set(slots) == planned and len(slots) == len(planned), "Experiment schedule mismatch")
    if complete:
        require(not study.export["accounting"]["missing_job_ids"], "Missing Slurm accounting IDs")
    tables = Tables(plan)
    recorded, candidates, seen = set(), {}, set()
    reasons, grades = Counter(), Counter()
    for folder in sorted((study.root / "runs").glob("*")):
        name = folder.name
        prefix = f"runs/{name}/"
        trace = prefix + "trace.jsonl"
        rows = events(study.file(trace))
        samples = events(study.file(trace + ".samples"))
        grade = study.file(prefix + "check.txt").read_text().strip()
        require(grade in ("pass", "fail"), f"Missing grade {name}")
        grades[grade] += 1
        meta = rows[0]
        slot = (meta["task_id"], meta["rep"])
        require(slot in planned and slot not in recorded, f"Unexpected or duplicate recording {slot}")
        recorded.add(slot)
        if historical:
            for suffix in ("trace.jsonl", "trace.jsonl.samples", "check.txt", "check.log"):
                require(study.hashes[prefix + suffix] == original.hashes[prefix + suffix],
                        f"Historical recording differs from baseline {name} {suffix}")
        tools = check_record(rows, name, slot)
        check_worker(original if historical else study, None if historical else plan,
                     rows, samples, tools, slot[1], complete)
        tables.add(trace, rows, tools, samples, grade, True, tools)
        if replayable(tools):
            candidates[name] = meta, grade, tools
    expected = set(itertools.product(candidates, SIZES, range(3)))
    invalid = 0
    for path in sorted((study.root / "replays").glob("*.jsonl")):
        trace = "replays/" + path.name
        groups = by_rep(events(study.file(trace)))
        series = by_rep(events(study.file(trace + ".samples")))
        for rep, rows in groups.items():
            meta = rows[0]
            run, n = meta["run_id"], meta["cores"]
            key = run, n, rep
            require(key in expected and key not in seen, f"Unexpected or duplicate replay {key}")
            require(path.stem == f"{run}__c{n}_j{meta['provenance']['slurm_job_id']}", f"Replay ID {key}")
            seen.add(key)
            tools, issues = check_replay(rows, candidates[run], key)
            check_worker(study, plan, rows, series[rep], tools, rep, complete)
            tables.add(trace, rows, tools, series[rep], rows[-1]["check"], not issues, candidates[run][2])
            invalid += bool(issues)
            reasons.update(issues)
    tables.reconcile(study.root)
    missing_records = sorted(planned - recorded)
    missing_repetitions = len(expected - seen)
    if complete:
        require(not missing_records and not missing_repetitions,
                f"Incomplete campaign. Missing recordings {missing_records}, missing repetitions {missing_repetitions}")
    return dict(study_id=plan["study_id"], protocol=plan["protocol"], verified_checksums=len(study.hashes),
                baseline_checksums=len(original.hashes), planned_recordings=len(planned),
                recordings=len(recorded), grades=dict(grades), missing_recordings=missing_records,
                replay_candidates=len(candidates), expected_repetitions=len(expected),
                measured_repetitions=len(seen), missing_repetitions=missing_repetitions,
                valid_repetitions=len(seen)-invalid, scientific_invalids=invalid,
                invalid_reasons=dict(reasons), tool_calls=sum(tables.calls.values()),
                cpu_samples=sum(tables.samples.values()))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--complete", action="store_true", help="Require all expected slots and completed jobs")
    args = parser.parse_args(argv)
    try:
        report = verify(args.root, args.baseline, args.complete)
    except (ValueError, OSError, KeyError, TypeError, IndexError, AttributeError, OverflowError, csv.Error) as exc:
        print(f"Verification failed. {type(exc).__name__} {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
