"""Offline checks for isolated scratch space, repeated traces and Git links."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from harness import replay, study


class ReplayWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.input = self.root / "input"
        self.repo = self.input / "repo"
        self.git = self.repo / ".git"
        self.git.mkdir(parents=True)
        self.output = self.work / "replay.jsonl"
        self.trace = self.input / "trace.jsonl"
        self.trace.write_text(json.dumps(dict(type="meta", run_id="fixture", task="c1_t01")))
        self.argv = ["replay.py", "--trace", str(self.trace), "--repo", str(self.repo),
                     "--out", str(self.output), "--study-rep", "2"]
        for mock in (patch.object(replay, "STUDY_WORK", self.work),
                     patch.object(replay, "STUDY_INPUT", self.input),
                     patch.object(Path, "cwd", return_value=self.work),
                     patch.object(sys, "argv", self.argv),
                     patch.dict(os.environ, {"STUDY_DEDICATED_CGROUP": "0"})):
            mock.start()
            self.addCleanup(mock.stop)

    def test_isolated_replay_uses_recording_path_and_rep_id(self):
        (self.repo / "node_modules").symlink_to(self.root / "deps")
        tool = dict(type="tool", run_id="fixture", step=1, cmd="test -L node_modules", rc=0,
                    wall=.01, git_before="a" * 40)
        self.trace.write_text(self.trace.read_text() + "\n" + json.dumps(tool))
        with patch.object(replay, "restore") as restore, redirect_stdout(io.StringIO()):
            replay.main()
        restore.assert_called_once_with(str(self.work / "repo"), tool["git_before"])
        self.assertTrue((self.work / "repo/node_modules").is_symlink())
        events = study.event_file(self.output)
        self.assertEqual([e["rep"] for e in events], [2, 2, 2])
        self.assertEqual(events[1]["rc"], 0)
        self.assertTrue(all(e["rep"] == 2 for e in study.event_file(Path(str(self.output)+".samples"))))

    def test_existing_work_and_unrelated_paths_are_untouched(self):
        sentinel = self.root / "unrelated"
        sentinel.write_text("intact")
        (self.work / "repo").symlink_to(sentinel)
        with self.assertRaisesRegex(ValueError, "empty"):
            replay.main()
        self.assertEqual(sentinel.read_text(), "intact")
        self.assertTrue((self.work / "repo").is_symlink())
        self.assertFalse(self.output.exists())

    def test_refuses_linked_git_directory_and_nested_git_files(self):
        target = self.repo / "unrelated"
        self.git.rename(target)
        self.git.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "Git directory"):
            replay.main()
        self.git.unlink()
        target.rename(self.git)
        (self.git / "HEAD").symlink_to(self.trace)
        with self.assertRaisesRegex(ValueError, "linked Git metadata"):
            replay.main()
        self.assertTrue(self.trace.read_text())

    def test_fresh_host_scratch_for_each_study_repetition(self):
        for name in ("logs", "staging", "replays"):
            (self.root / name).mkdir()
        directories = []

        def launch(args, **kwargs):
            work = Path(args[0])
            self.assertFalse(any(work.iterdir()))
            self.assertTrue(all(not d.exists() for d in directories))
            directories.append(work)
            rep = int(args[args.index("--study-rep")+1])
            self.assertEqual(rep, len(directories) - 1)
            (work / "repo").mkdir()
            (work / "repo/ignored-product").write_text("built")
            for suffix in ("", ".samples"):
                (work / ("replay.jsonl" + suffix)).write_text(json.dumps({"rep": rep}) + "\n")
            return subprocess.CompletedProcess(args, 0)

        with patch.object(study, "sandbox", side_effect=lambda root, work, *args, **kw: [str(work)]), \
             patch.object(study.subprocess, "run", side_effect=launch), \
             patch.object(study, "validate_replay") as validate, redirect_stdout(io.StringIO()):
            study.run_replay(self.root, [4], "c1_t01__rec_c8_r1_j42")
        validate.assert_called_once()
        self.assertEqual(len(set(directories)), 3)
        self.assertTrue(all(not d.exists() for d in directories))
        outputs = list((self.root / "replays").iterdir())
        self.assertEqual(len(outputs), 2)
        for path in outputs:
            self.assertEqual([e["rep"] for e in study.event_file(path)], [0, 1, 2])
