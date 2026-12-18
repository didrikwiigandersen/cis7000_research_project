"""Synthetic, temporary logs only. No model, scheduler or repository is required."""
from contextlib import redirect_stdout
import csv
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from harness import analyze
from harness import analysis_metrics as metrics


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


class StudyAnalysis(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def read(self, name):
        with (self.root / (name + ".csv")).open(newline="") as f:
            return list(csv.DictReader(f))

    def export(self):
        with redirect_stdout(io.StringIO()):
            analyze.analyze(self.root)

    def record(self, task="c1_t01", rep=1, job=11, grade="pass", platform="betty",
               timed_out=False, status="complete"):
        run = f"{task}__rec_c8_r{rep}_j{job}"
        path = self.root / "runs" / run / "trace.jsonl"
        events = [
            dict(type="meta", platform=platform, task_id=task, rep=rep, affinity=8,
                 slurm_cpus="8", topology={"cpu_model": "Example"}, host="node"),
            dict(type="llm", step=1, wall=4, ttft=.5, prompt_tokens=7, completion_tokens=2),
            dict(type="tool", step=1, wall=2, cpu=4, rc=0, timed_out=timed_out, cmd="pytest"),
            dict(type="llm", step=2, wall=1, ttft=.25, prompt_tokens=12, completion_tokens=3),
            dict(type="done", step=2),
            dict(type="end", status=status, total_wall=8, worker_wall=8, worker_cpu=6,
                 worker_cpu_pct=9.375, worker_cpu_source="rusage+proc"),
        ]
        write(path, [dict(e, run_id=run) for e in events])
        (path.parent / "check.txt").write_text(grade)
        write(Path(str(path) + ".samples"), [
            dict(type="cpu_sample", run_id=run, cores=8, rep=rep, ts=10, elapsed_s=8,
                 interval_s=8, cpu_s=6, cpu_cores=.75, cpu_pct=9.375, phase="llm", step=2,
                 source="rusage+proc")])
        return run

    def replay(self, run, cores, times, job=22, platform="betty", change=lambda e: None):
        path = self.root / "replays" / f"{run}__c{cores}_j{job}.jsonl"
        rows, samples = [], []
        for rep, wall in enumerate(times):
            labels = dict(run_id=run, rep=rep, cores=cores)
            events = [
                dict(type="replay_meta", **labels, affinity=cores, platform=platform,
                     task_id=run.split("__")[0]),
                dict(type="replay_tool", **labels, rc=0, rc_recorded=0, step=1, wall=wall, cpu=2),
                dict(type="replay_end", **labels, tool_wall_total=wall, check="pass",
                     status="complete", rc_mismatches=0, worker_cpu=2, worker_wall=wall,
                     worker_cpu_pct=200 / wall / cores, worker_cpu_source="rusage+proc"),
            ]
            change(events)
            rows.extend(events)
            samples.append(dict(type="cpu_sample", **labels, ts=123, elapsed_s=wall,
                                interval_s=wall, cpu_s=2, cpu_cores=2 / wall,
                                cpu_pct=200 / wall / cores, phase="tool", step=1,
                                source="rusage+proc"))
        write(path, rows)
        write(Path(str(path) + ".samples"), samples)
        return path

    def test_pairing_weighting_and_raw_exports(self):
        # The per-task means are 2 and 8. A pooled per-recording mean would be 4.
        for task, rep, baseline in [("c1_t01", 1, 4), ("c1_t01", 2, 12), ("c1_t02", 1, 32)]:
            run = self.record(task, rep)
            self.replay(run, 1, [baseline, baseline + 1, baseline - 1])
            self.replay(run, 4, [2, 4, 9])
        self.record("c1_t02", 2, grade="fail", status="max_steps")
        self.record("c1_t03", platform="aws", grade="fail")
        self.export()
        summary = self.read("experiment_summary")
        rows = {r["stage"]: r for r in summary if r["scope"] == "level"
                and r["platform"] == "betty" and r["cores"] in ("4", "8")}
        live = rows["record"]
        self.assertEqual((live["n_runs"], live["n_tasks"], live["n_pass"]), ("4", "2", "3"))
        self.assertEqual(float(live["pass_rate_pct"]), 75)
        self.assertEqual(float(live["util_pct"]), 25)
        self.assertEqual(float(live["tool_share_pct"]), 25)
        self.assertEqual(float(live["mean_ttft"]), .375)
        paired = rows["replay"]
        for k, want in dict(speedup=5, efficiency=1.25, estimated_total=10, allocated_cpu_s=16,
                            active_cpus=.4, util_pct=10, tool_wall=4, n_runs=3, n_tasks=2).items():
            self.assertAlmostEqual(float(paired[k]), want, msg=k)
        self.assertTrue(all(float(r["speedup"]) == 1 for r in summary if r["cores"] == "1"))
        self.assertEqual(len(self.read("tool_calls")), 5 + 18)
        self.assertEqual(self.read("tool_calls")[-1]["category"], "testing")
        self.assertEqual(len(self.read("cpu_samples")), 5 + 18)
        self.assertEqual(self.read("record_runs")[0]["sample_status"], "complete")
        self.assertEqual(len(self.read("experiment_manifest")), 120 + 3 * 21)

    def test_exclude_invalid_cells_and_keep_reason(self):
        run = self.record()
        self.replay(run, 1, [1, 2, 3])
        self.replay(run, 2, [1, 2, 3], change=lambda e: e[-1].update(check="fail"))
        self.replay(run, 4, [1, 2, 3], change=lambda e: e[1].update(rc=2))
        self.replay(run, 8, [1, 2, 3], change=lambda e: e[1].update(timed_out=True))
        self.replay(run, 16, [1, 2, 3], change=lambda e: e[-1].pop("check"))
        self.replay(run, 32, [1, 2, 3], change=lambda e: e[1].update(step=3))
        self.replay(run, 64, [1, 2, 3], change=lambda e: e[0].update(slurm_cpus="8"))
        self.export()
        cells = self.read("replay_cells")
        reasons = {int(r["cores"]): r["reason"] for r in cells}
        for c, reason in [(2, "failed_grade"), (4, "rc_mismatch"), (8, "replay_timeout"),
                          (16, "unverified"), (32, "tool_sequence_mismatch"), (64, "cpu_mismatch")]:
            self.assertIn(reason, reasons[c])
        self.assertEqual({r["cores"] for r in self.read("experiment_summary")
                          if r["stage"] == "replay"}, {"1"})

    def test_duplicates_incomplete_and_missing_baseline(self):
        run = self.record()
        self.replay(run, 1, [3, 4, 5])
        self.replay(run, 1, [5], job=23)
        self.replay(run, 2, [1, 2, 3])
        path = self.replay(run, 4, [1])
        with path.open("a") as f:
            f.write('{"type":')
        self.record("c1_t02")
        self.record("c1_t02", job=12)
        self.record("c1_t03", timed_out=True)
        self.export()
        self.assertFalse(any(r["stage"] == "replay" for r in self.read("experiment_summary")))
        manifest = self.read("experiment_manifest")
        self.assertEqual(sum(r["status"] == "duplicate" for r in manifest), 4)
        self.assertEqual(sum(r["stage"] == "replay" and r["status"] == "missing"
                             for r in manifest), 14)
        self.assertTrue(any("malformed_line" in r["reason"] for r in manifest))
        self.assertTrue(any("record_timeout" in r["reason"] and r["eligible"] == "0"
                            for r in manifest))

    def test_quarantine_crossed_identifiers(self):
        run = self.record()
        self.replay(run, 1, [1], platform="aws")
        self.replay(run, 2, [1], change=lambda e: e[1].update(run_id="different"))
        self.replay(run, 4, [1], change=lambda e: e[0].update(task_id="c2_t02"))
        self.replay(run, 8, [1], change=lambda e: e[1].update(rep=6))
        self.replay(run, 16, [1], change=lambda e: e[0].update(cpu_quota=8))
        self.export()
        self.assertTrue(all(r["valid"] == "0" for r in self.read("replay_cells")))
        reasons = {int(r["cores"]): r["reason"] for r in self.read("replay_cells")}
        for core, text in [(1, "ineligible_source"), (2, "run_id_mismatch"),
                           (4, "task_mismatch"), (16, "cpu_quota")]:
            self.assertIn(text, reasons[core])

    def test_shared_worker_allocation_and_incomplete_series(self):
        run = self.record()
        self.replay(run, 2, [3], change=lambda events: events[0].update(
            allocated_cpus=2, slurm_cpus="64", shared_allocation=True))
        sample = self.root / "runs" / run / "trace.jsonl.samples"
        write(sample, [dict(json.loads(sample.read_text()), interval_s=1)])
        self.export()
        self.assertEqual(self.read("replay_cells")[0]["valid"], "1")
        self.assertEqual(self.read("record_runs")[0]["sample_status"], "incomplete")
        self.assertEqual(self.read("cpu_samples")[0]["valid"], "0")

    def test_cli_and_strict_coverage(self):
        command = [sys.executable, analyze.__file__, str(self.root), "--strict"]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(len(self.read("experiment_manifest")), 60)
        for task in metrics.TASKS:
            for rep in metrics.RECORD_REPS:
                run = self.record(task, rep, grade="pass" if rep == 1 else "fail")
                if rep == 1:
                    for c in metrics.CPUS:
                        self.replay(run, c, [3, 4, 5])
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.read("record_runs")), 60)
        self.assertEqual(len(self.read("replay_cells")), 20 * 7 * 3)
        self.assertEqual(len(self.read("experiment_manifest")), 60 + 20 * 7 * 3)

    def test_categories(self):
        for command, expected in [
            ("ls -a && grep foo src/a.py", "inspection"),
            ("cat <<'EOF' > f.py\nHello\nEOF", "modification"),
            ("cmake --build build -j 4", "build"), ("cargo test --offline", "testing"),
            ("python3 foo.py", "execution"), ("sleep 5", "waiting"), ("npm ci", "environment"),
            ("ls && pytest", "mixed/unclassified"), ("unknown", "mixed/unclassified"),
        ]:
            self.assertEqual(metrics.category(command), expected, command)


if __name__ == "__main__":
    unittest.main()
