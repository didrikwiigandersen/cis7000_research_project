"""Test CPU counter scope without requiring Slurm, Linux or a live cgroup."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from harness import metrics


class CounterScopeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.proc = root / "proc"
        self.cgroup = root / "sys/fs/cgroup"
        (self.proc / "self").mkdir(parents=True)
        self.cgroup.mkdir(parents=True)
        self.job = {"SLURM_JOB_ID": "42", "STUDY_DEDICATED_CGROUP": "1"}
        for mock in (patch.object(metrics, "PROC", self.proc),
                     patch.object(metrics, "CGROUP", self.cgroup),
                     patch.dict(os.environ, self.job, clear=True)):
            mock.start()
            self.addCleanup(mock.stop)

    def counter(self, path):
        (self.proc / "self/cgroup").write_text(f"0::/{path}\n")
        group = self.cgroup / path
        group.mkdir(parents=True, exist_ok=True)
        (group / "cpu.stat").write_text("usage_usec 3000000\n")
        return metrics.CPUClock()

    def test_namespace_root_or_wrong_job_never_counts_as_dedicated(self):
        for path in ("", "system.slice", "job_142", "job_420/step_batch", "other_job_42"):
            with self.subTest(path=path):
                clock = self.counter(path)
                self.assertIsNone(clock.group)
                self.assertTrue(clock.source.startswith("rusage"))

    def test_exact_slurm_job_still_honors_shared_worker_flag(self):
        path = "system.slice/slurmstepd.scope/job_42/step_batch/task_0"
        clock = self.counter(path)
        self.assertEqual(clock.source, "slurm_cgroup_v2")
        self.assertEqual(clock.read(), 3)
        os.environ["STUDY_DEDICATED_CGROUP"] = "0"
        self.assertIsNone(self.counter(path).group)

    def test_standalone_opt_in_requires_a_non_root_group(self):
        del os.environ["SLURM_JOB_ID"]
        self.assertIsNone(self.counter("").group)
        self.assertEqual(self.counter("worker").source, "cgroup_v2")
        del os.environ["STUDY_DEDICATED_CGROUP"]
        self.assertIsNone(self.counter("worker").group)
