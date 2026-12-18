"""Local scheduling and sandbox argument tests. No jobs, model calls or containers."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from harness import study


TASKS = [f"c{level}_t{i:02d}" for level in range(1, 5) for i in range(1, 6)]
SIZES = (1, 2, 4, 8, 16, 32, 64)


def write_events(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


class StudyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for d in ("runs", "replays", "staging", "logs", "locks"):
            (self.root / d).mkdir()
        for mock in [
            patch.dict(os.environ, {"SWEEP": str(self.root), "STUDY_PLATFORM": "fixture",
                                    "OPENAI_API_KEY": "test-token", "AWS_SECRET_ACCESS_KEY": "secret",
                                    "PATH": "/usr/bin:/bin"}, clear=True),
            patch.object(study.subprocess, "run", side_effect=AssertionError("worker executed")),
            patch.object(study.relay, "probe", side_effect=AssertionError("model contacted")),
        ]:
            mock.start()
            self.addCleanup(mock.stop)

    def record(self, task, rep=1, job=11, grade="pass", status="complete"):
        run = f"{task}__rec_c8_r{rep}_j{job}"
        path = self.root / "runs" / run
        (path / "repo/.git").mkdir(parents=True)
        (path / "repo/.git/HEAD").write_text("ref: refs/heads/main\n")
        (path / "check.txt").write_text(grade + "\n")
        rows = [
            dict(type="meta", task_id=task, task=f"/study/{task}/task.md", affinity=8,
                 cores=8, rep=rep, platform="fixture", model=study.MODEL, git_init="a" * 40),
            dict(type="llm", step=1, wall=1),
            dict(type="tool", step=1, wall=1, cpu=1, cmd="ls", rc=0, timed_out=False,
                 git_before="a" * 40, git_after="b" * 40),
            dict(type="llm", step=2, wall=1), dict(type="done", step=2),
            dict(type="end", status=status, total_wall=4, worker_cpu=1, worker_wall=4),
        ]
        write_events(path / "trace.jsonl", [dict(r, run_id=run) for r in rows])
        write_events(path / "trace.jsonl.samples", [
            dict(type="cpu_sample", run_id=run, rep=rep, cores=8, elapsed_s=4,
                 interval_s=4, cpu_s=1, cpu_cores=.25, cpu_pct=3.125, phase="llm", step=2)])
        return run

    def replay(self, run, size, job=22, reps=(0, 1, 2), actual=None):
        path = self.root / "replays" / f"{run}__c{size}_j{job}.jsonl"
        rows, samples = [], []
        for rep in reps:
            labels = dict(run_id=run, rep=rep, cores=actual or size)
            rows.extend([
                dict(type="replay_meta", **labels, affinity=actual or size, platform="fixture",
                     task_id=run.split("__")[0], tool_count=1),
                dict(type="replay_tool", **labels, step=1, rc=0, rc_recorded=0, wall=1, cpu=1,
                     timed_out=False, rc_mismatch=False),
                dict(type="replay_end", **labels, status="complete", check="pass", check_rc=0,
                     tool_wall_total=1, worker_wall=2, worker_cpu=1, timeouts=0, rc_mismatches=0),
            ])
            samples.append(dict(type="cpu_sample", **labels, elapsed_s=2, interval_s=2,
                                cpu_s=1, cpu_cores=.5, cpu_pct=50 / size, phase="tool", step=1))
        write_events(path, rows)
        write_events(Path(str(path) + ".samples"), samples)
        return path

    def test_matrix_includes_pilot_exactly_once(self):
        slots = study.recordings()
        self.assertEqual(slots[:4], [(t, 1) for t in study.PILOT])
        self.assertCountEqual([t[:2] for t in study.PILOT], ["c1", "c2", "c3", "c4"])
        self.assertEqual(len(slots), 60)
        for rep in range(1, 4):
            self.assertCountEqual(slots[20 * (rep-1):20 * rep], [(task, rep) for task in TASKS])

    def test_replay_order_covers_all_paired_sizes_once(self):
        names = [f"{task}__rec_c8_r1_j1" for task in study.PILOT]
        pilot = list(study.replay_order(names, pilot=True))
        jobs = list(study.replay_order(names))
        self.assertEqual(jobs, list(study.replay_order(reversed(names))))
        self.assertEqual(jobs[:len(pilot)], pilot)
        self.assertCountEqual(pilot, [(run, c) for run in names for c in (1, 8, 64)])
        self.assertCountEqual(jobs, [(run, c) for run in names for c in SIZES])
        self.assertEqual(list(study.replay_order([])), [])

    def test_parallel_replay_keeps_workers_disjoint_and_64_cpu_job_alone(self):
        allowed = list(range(3, 163, 2))  # Non-contiguous affinity with spare CPUs.
        jobs = [("a", 1), ("b", 8), ("c", 8), ("d", 1), ("full", 64),
                ("done", 4), ("left", 32), ("right", 32)]
        sizes = dict(jobs)
        lock = threading.Lock()
        small = threading.Barrier(4, timeout=5)
        halves = threading.Barrier(2, timeout=5)
        active, completed = set(), []

        def run(root, cpus, name):
            with lock:
                self.assertEqual(len(cpus), sizes[name])
                self.assertTrue(active.isdisjoint(cpus))
                self.assertTrue(set(cpus).issubset(allowed[:64]))
                if name == "full":
                    self.assertCountEqual(completed, ["a", "b", "c", "d"])
                    self.assertEqual(cpus, allowed[:64])
                if name in ("left", "right"):
                    self.assertIn("full", completed)
                active.update(cpus)
            if len(cpus) < 32:
                small.wait()
            elif len(cpus) == 32:
                halves.wait()
            with lock:
                completed.append(name)
                active.difference_update(cpus)

        with patch.object(study, "replay_ready", side_effect=lambda root, run, n: run == "done"), \
                patch.object(study, "replay_cell", side_effect=run):
            study.parallel_replays(self.root, allowed, jobs, 4)
        self.assertCountEqual(completed, [name for name in sizes if name != "done"])

    def test_parallel_replay_bounds_and_failure_propagation(self):
        allowed = list(range(64))
        for limit, cpus in [(0, allowed), (5, allowed), (2, allowed[:63]), (2, [1] * 64)]:
            with self.assertRaises(ValueError):
                study.parallel_replays(self.root, cpus, [], limit)
        for jobs in [[("failed", 1)], [("failed", 8), ("later", 64)]]:
            with patch.object(study, "replay_cell", side_effect=RuntimeError("failed worker")) as cell:
                with self.assertRaisesRegex(RuntimeError, "failed worker"):
                    study.parallel_replays(self.root, allowed, jobs, 2)
                cell.assert_called_once_with(self.root, allowed[:jobs[0][1]], "failed")

    def test_parallel_replay_requires_explicit_standalone_aws_opt_in(self):
        with patch.object(study.os, "sched_getaffinity", create=True, return_value=set(range(64))), \
                patch.object(study.os, "umask"), patch.object(study, "require_validation"), \
                patch.object(study, "successful", return_value=["run"]), \
                patch.object(study, "parallel_replays") as parallel, \
                patch.object(study, "replay_cell") as single, redirect_stderr(io.StringIO()):
            for phase, limit, platform, slurm in [
                ("pilot-replay", 2, "betty", ""), ("replay", 4, "aws", "42"),
                ("cell", 2, "aws", ""), ("orders", 2, "aws", ""), ("replay", 5, "aws", ""),
            ]:
                with patch.dict(os.environ, STUDY_PLATFORM=platform, SLURM_JOB_ID=slurm), \
                        patch.object(sys, "argv", ["study.py", phase, "--parallel-replays", str(limit)]), \
                        self.assertRaises(SystemExit) as error:
                    study.main()
                self.assertEqual(error.exception.code, 2)
            with patch.dict(os.environ, STUDY_PLATFORM="aws"), \
                    patch.object(sys, "argv", ["study.py", "replay"]):
                study.main()
            parallel.assert_not_called()
            self.assertEqual(single.call_count, 7)
            with patch.dict(os.environ, STUDY_PLATFORM="aws", STUDY_DEDICATED_CGROUP="1"), \
                    patch.object(sys, "argv", ["study.py", "pilot-replay", "--parallel-replays", "4"]):
                study.main()
                self.assertEqual(os.environ["STUDY_DEDICATED_CGROUP"], "0")
            parallel.assert_called_once_with(self.root, list(range(64)),
                                              list(study.replay_order(["run"], pilot=True)), 4)

    def test_orders_selects_pilot_or_complete_cohort(self):
        def orders(*extra):
            with patch.object(sys, "argv", ["study.py", "orders", *extra]), \
                    patch.object(study.os, "sched_getaffinity", create=True, return_value={0}), \
                    patch.object(study.os, "umask"), patch.object(study, "require_validation"), \
                    redirect_stdout(io.StringIO()) as output:
                study.main()
            return output.getvalue().splitlines()

        pilot_runs = [self.record(t) for t in study.PILOT]
        self.replay(pilot_runs[0], 1)
        self.assertCountEqual(orders("--cohort", "pilot-replay"),
                              [f"{r} {c}" for r in pilot_runs for c in (1, 8, 64)
                               if (r, c) != (pilot_runs[0], 1)])
        with self.assertRaises(RuntimeError):
            orders()
        extra = self.record(*study.recordings()[4])
        self.assertCountEqual(orders("--cohort", "priority-replay"),
                              [f"{r} {c}" for r in pilot_runs + [extra] for c in (1, 8, 64)
                               if (r, c) != (pilot_runs[0], 1)])
        for task, rep in study.recordings()[5:]:
            self.record(task, rep)
        full = orders("--cohort", "replay")
        self.assertEqual(len(full), 60 * 7 - 1)
        self.assertEqual(full, orders())

    def test_pilot_uses_disjoint_affinity_sets(self):
        key = self.root / "fixture-key"
        key.write_text("synthetic")
        allowed = set(range(1, 33, 2))
        with patch.dict(os.environ, dict(STUDY_KEY_FILE=str(key), OPENAI_BASE_URL="http://test.invalid/v1")), \
                patch.object(sys, "argv", ["study.py", "pilot"]), patch.object(study.os, "umask"), \
                patch.object(study.os, "sched_getaffinity", create=True, return_value=allowed), \
                patch.object(study, "require_validation"), patch.object(study, "verify"), \
                patch.object(study.relay, "probe", return_value={}), \
                patch.object(study.relay, "serve", return_value=nullcontext()), \
                patch.object(study, "capture") as capture, redirect_stdout(io.StringIO()):
            study.main()
        self.assertCountEqual([(c.args[2], c.args[3]) for c in capture.call_args_list],
                              [(task, 1) for task in study.PILOT])
        lanes = {tuple(c.args[1]) for c in capture.call_args_list}
        self.assertEqual(len(lanes), 2)
        self.assertTrue(all(len(lane) == 8 for lane in lanes))
        self.assertEqual(set().union(*lanes), allowed)

    def test_single_worker_retains_the_four_fixed_eight_cpu_slots(self):
        key = self.root / "fixture-key"
        key.write_text("synthetic")
        allowed = {28, 29, 30, 31, 32, 33, 34, 42}
        with patch.dict(os.environ, STUDY_RECORD_WORKERS="1", STUDY_KEY_FILE=str(key),
                        OPENAI_BASE_URL="http://test.invalid/v1"), \
                patch.object(sys, "argv", ["study.py", "pilot"]), patch.object(study.os, "umask"), \
                patch.object(study.os, "sched_getaffinity", create=True, return_value=allowed), \
                patch.object(study, "require_validation"), patch.object(study, "verify"), \
                patch.object(study.relay, "probe", return_value={}), \
                patch.object(study.relay, "serve", return_value=nullcontext()), \
                patch.object(study, "capture") as capture, redirect_stdout(io.StringIO()):
            study.main()
        self.assertEqual([(set(c.args[1]), c.args[2], c.args[3]) for c in capture.call_args_list],
                         [(allowed, task, 1) for task in study.PILOT])

    def test_recording_resume_and_grade_filter(self):
        self.assertFalse(study.record_exists(self.root, study.PILOT[0], 1))
        passed = [self.record(t) for t in study.PILOT[:3]]
        self.record(study.PILOT[-1], grade="fail", status="max_steps")
        self.assertEqual(list(study.successful(self.root, pilot=True)), passed)
        # A real graded failure consumes its slot too. Resuming cannot silently resample.
        for task in study.PILOT:
            study.capture(self.root, list(range(8)), task, 1, None)
        with self.assertRaises(RuntimeError):
            list(study.successful(self.root, pilot=False))
        self.record(study.PILOT[0], job=42)
        with self.assertRaises(RuntimeError):
            study.record_exists(self.root, study.PILOT[0], 1)

    def test_reject_incomplete_recordings(self):
        for task, changes in zip(TASKS, (dict(grade="unknown"), dict(status="error"))):
            self.record(task, **changes)
            with self.assertRaises(RuntimeError):
                study.record_exists(self.root, task, 1)
        path = self.root / "runs" / self.record(TASKS[2]) / "trace.jsonl.samples"
        path.write_text("")
        with self.assertRaises(RuntimeError):
            study.record_exists(self.root, TASKS[2], 1)

    def test_tool_timeout_consumes_recording_slot_but_disqualifies_replay(self):
        runs = [self.record(t) for t in study.PILOT]
        trace = self.root / "runs" / runs[0] / "trace.jsonl"
        rows = study.event_file(trace)
        rows[2].update(timed_out=True, rc=-9)
        write_events(trace, rows)
        self.assertTrue(study.record_exists(self.root, study.PILOT[0], 1))
        self.assertEqual(list(study.successful(self.root, pilot=True)), runs[1:])

    def test_replay_resume_rejects_duplicates_partial_and_wrong_allocation(self):
        run = self.record(TASKS[0])
        self.assertFalse(study.replay_ready(self.root, run, 1))
        self.replay(run, 1)
        self.assertTrue(study.replay_ready(self.root, run, 1))
        study.replay_cell(self.root, [7], run)  # Existing cell bypasses the worker.
        self.replay(run, 1, job=23)
        self.replay(run, 2, reps=(0, 1))
        self.replay(run, 4, reps=(0, 0, 2))
        self.replay(run, 8, actual=4)
        self.replay(run, 16, reps=())
        path = self.replay(run, 32)
        rows = study.event_file(path)
        rows[2].update(check="fail", check_rc=127)
        write_events(path, rows)
        for size in (1, 2, 4, 8, 16, 32):
            with self.subTest(cores=size), self.assertRaises(RuntimeError):
                study.replay_ready(self.root, run, size)

    def test_orders_dont_resample_divergence_and_abort_on_partial_replay(self):
        run = self.record(TASKS[0])
        path = self.replay(run, 8)
        rows = study.event_file(path)
        rows[1].update(rc=1, rc_mismatch=True)
        rows[2].update(check="fail", check_rc=1, rc_mismatches=1)
        rows[4].update(timed_out=True, rc=-9)
        write_events(path, rows)
        self.assertTrue(study.replay_ready(self.root, run, 8))
        study.replay_cell(self.root, list(range(8)), run)
        with patch.object(sys, "argv", ["study.py", "orders"]), \
                patch.object(study.os, "sched_getaffinity", create=True, return_value={0}), \
                patch.object(study.os, "umask"), patch.object(study, "require_validation"), \
                patch.object(study, "successful", return_value=[run]):
            with redirect_stdout(io.StringIO()) as output:
                study.main()
            self.assertCountEqual(output.getvalue().splitlines(), [f"{run} {s}" for s in SIZES if s != 8])
            self.replay(run, 64, reps=(0,))
            with redirect_stdout(io.StringIO()) as output, self.assertRaises(RuntimeError):
                study.main()
            self.assertEqual(output.getvalue(), "")

    def test_replay_does_not_publish_partial_infrastructure_output(self):
        run = self.record(TASKS[0])

        def interrupted(args, **kwargs):
            work = Path(args[0])
            (work / "replay.jsonl").write_text('{"type":"replay_meta"')
            (work / "replay.jsonl.samples").touch()
            return study.subprocess.CompletedProcess(args, 0)

        with patch.object(study, "sandbox", side_effect=lambda root, work, *a, **kw: [str(work)]), \
                patch.object(study.subprocess, "run", side_effect=interrupted), \
                redirect_stdout(io.StringIO()), self.assertRaises(RuntimeError):
            study.replay_cell(self.root, [2], run)
        self.assertFalse(list((self.root / "replays").iterdir()))
        self.assertTrue(list((self.root / "staging").glob("*.jsonl")))

    def test_validation_requires_marker_and_all_correct_outcomes(self):
        audit = self.root / "logs/validation_fixture"
        audit.mkdir()
        marker, scores = audit / "validated", audit / "checks.txt"
        lines = [f"{task} starter 1\n{task} solution 0\n" for task in TASKS]
        scores.write_text("".join(lines))
        with self.assertRaises(RuntimeError):
            study.require_validation(self.root)
        marker.touch()
        for invalid in ("", "".join(lines[:-1]), "".join(lines).replace("starter 1", "starter 0", 1),
                        "".join(lines).replace("solution 0", "solution 1", 1)):
            scores.write_text(invalid)
            with self.assertRaises(RuntimeError):
                study.require_validation(self.root)
        scores.write_text("".join(lines))
        study.require_validation(self.root)

    def test_sandbox_separates_live_and_grading_mounts(self):
        work, source, proxy = self.root / "work", self.root / "input", self.root / "relay.sock"
        work.mkdir()
        source.mkdir()
        proxy.touch()
        for name in ("envs/tools", "node", "cargo", "rustup", "cache/l4/node_modules"):
            (self.root / name).mkdir(parents=True)
        live = study.sandbox(self.root, work, [1, 3], "c4_t01", proxy=proxy, rep=1)
        grading = study.sandbox(self.root, work, [1, 3], "c4_t01", grade=True, source=source)
        for args in (live, grading):
            self.assertEqual(args[:4], ["taskset", "-c", "1,3", "bwrap"])
            for opt in ["--clearenv", "--unshare-all", "--die-with-parent", "--new-session"]:
                self.assertIn(opt, args)
            env = {args[i+1]: args[i+2] for i, arg in enumerate(args) if arg == "--setenv"}
            self.assertEqual(env["STUDY_CPUS"], "2")
            self.assertEqual(env["MAKEFLAGS"], "-j2")
            self.assertEqual(env["CARGO_NET_OFFLINE"], "true")
            self.assertEqual(env["npm_config_offline"], "true")
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
            self.assertFalse(any("test-token" in arg or "secret" in arg for arg in args))
            self.assertFalse(any("/solution" in arg for arg in args))
            self.assertNotIn("/", args)
        self.assertIn("/model.sock", live)
        self.assertNotIn("/model.sock", grading)
        self.assertNotIn("/input", live)
        self.assertIn("/input", grading)
        self.assertFalse(any(s.endswith(("/check.sh", "/ref")) for s in live))
        self.assertTrue(any(s.endswith("/check.sh") for s in grading))
        self.assertTrue(any(s.endswith("/ref") for s in grading))

    def test_cell_requires_supported_size_matching_affinity_and_passed_run(self):
        run = self.record(study.PILOT[0])
        failed = self.record(study.PILOT[1], grade="fail")
        with patch.object(study, "successful", side_effect=AssertionError("full cohort rescan")), \
                patch.object(study, "require_validation"), patch.object(study.os, "umask"), \
                patch.object(study.os, "sched_getaffinity", create=True, return_value={3, 7}), \
                patch.object(study, "replay_cell") as cell, redirect_stderr(io.StringIO()), \
                redirect_stdout(io.StringIO()):
            for name, size in [(run, "1"), (run, "3"), ("missing", "2"), (run, "x"),
                               (failed, "2"), (run + "wrong", "2")]:
                with patch.object(sys, "argv", ["study.py", "cell", "--cell", name, size]), \
                        self.assertRaises(SystemExit) as exc:
                    study.main()
                self.assertEqual(exc.exception.code, 2)
            cell.assert_not_called()
            with patch.object(sys, "argv", ["study.py", "cell", "--cell", run, "2"]):
                study.main()
            cell.assert_called_once_with(self.root, [3, 7], run)


if __name__ == "__main__":
    unittest.main()
