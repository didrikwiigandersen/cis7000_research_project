"""Local, offline smoke tests for recording, replay and CPU accounting."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error

from harness import agent, metrics, replay


def read_rows(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines()]


def stream(command):
    content = "```bash\n" + command + "\n```"
    body = dict(choices=[{"delta": {"content": content}}],
                usage={"prompt_tokens": 12, "completion_tokens": 8})
    return io.BytesIO(("data: " + json.dumps(body) + "\n\ndata: [DONE]\n\n").encode())


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.task = self.root / "c1_t01" / "task.md"
        self.task.parent.mkdir()
        self.task.write_text("Write hello to result.txt.")
        (self.root / "source-revision.txt").write_text("revision-test\n")
        self.trace = self.root / "trace.jsonl"
        self.out = self.root / "replay.jsonl"
        env = patch.dict(os.environ, {
            "SWEEP": str(self.root), "STUDY_PLATFORM": "local-test", "REP": "3",
            "SLURM_CPUS_PER_TASK": "8", "OPENAI_API_KEY": "private-token",
            "STUDY_PROXY_SOCKET": "", "STUDY_KEY_FILE": "", "STUDY_CPUS": "",
            "AGENT_SHELL_PREFIX": "env RUN_IN_PREFIX=yes", "MODEL": "",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        })
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("STUDY_DEDICATED_CGROUP", None)

    def record(self, *responses):
        argv = ["agent.py", "--repo", str(self.repo), "--task", str(self.task),
                "--trace", str(self.trace), "--base-url", "http://offline.invalid/v1",
                "--run-id", "c1_t01__rec_c8_r3_j42"]
        models = io.BytesIO(b'{"data": [{"id": "test-model"}]}')
        with patch.object(sys, "argv", argv), patch("urllib.request.urlopen",
                                                     side_effect=[models, *responses]) as urlopen:
            agent.main()
        for call in urlopen.call_args_list:
            self.assertEqual(call.args[0].get_header("Authorization"), "Bearer private-token")
        self.assertNotIn("private-token", self.trace.read_text())
        return read_rows(self.trace)

    def run_replay(self, *args):
        argv = ["replay.py", "--repo", str(self.repo), "--trace", str(self.trace),
                "--out", str(self.out), *args]
        with patch.object(sys, "argv", argv):
            replay.main()
        return read_rows(self.out)

    def check_samples(self, trace, rep, end):
        samples = [row for row in read_rows(str(trace) + ".samples") if row["rep"] == rep]
        self.assertGreater(len(samples), 0)
        self.assertAlmostEqual(sum(r["cpu_s"] for r in samples), end["worker_cpu"])
        self.assertAlmostEqual(sum(r["interval_s"] for r in samples), end["worker_wall"])
        self.assertAlmostEqual(samples[-1]["elapsed_s"], end["worker_wall"])
        for row in samples:
            self.assertGreater(row["interval_s"], 0)
            self.assertGreaterEqual(row["cpu_s"], 0)
            self.assertAlmostEqual(row["cpu_pct"], row["cpu_cores"] * 100 / row["cores"])
            self.assertEqual(row["source"], end["worker_cpu_source"])
        return samples

    def test_live_and_replay(self):
        cmd = 'test -z "$OPENAI_API_KEY" && test "$RUN_IN_PREFIX" = yes && echo hello > result.txt'
        rows = self.record(stream(cmd), stream("echo TASK_COMPLETE"))
        meta, tool, end = rows[0], rows[2], rows[-1]
        self.assertEqual(meta["platform"], "local-test")
        self.assertEqual(meta["provenance"]["source_revision"], "revision-test")
        self.assertEqual(meta["allocated_cpus"], 8)
        self.assertEqual(meta["task_id"], "c1_t01")
        self.assertEqual(end["status"], "complete")
        self.assertEqual(end["total_wall"], end["worker_wall"])
        self.assertFalse(tool["timed_out"])
        self.assertEqual(tool["rc"], 0)
        self.assertEqual(tool["cpu"], tool["cpu_user"] + tool["cpu_system"])
        self.assertNotEqual(tool["git_before"], tool["git_after"])
        self.check_samples(self.trace, 3, end)
        grade = self.root / "check.sh"
        grade.write_text('echo check >> "$(dirname "$0")/grades"\ngrep -qx hello "$1/result.txt"\n')
        replayed = self.run_replay("--reps", "2", "--check-script", str(grade))
        self.assertEqual((self.root / "grades").read_text().splitlines(), ["check", "check"])
        for rep in range(2):
            info, tool, end = [row for row in replayed if row["rep"] == rep]
            self.assertEqual(info["type"], "replay_meta")
            self.assertEqual(end["check"], "pass")
            self.assertEqual(end["rc_mismatches"], 0)
            self.assertEqual(end["status"], "complete")
            self.assertEqual(end["tool_wall_total"], tool["wall"])
            self.assertGreaterEqual(end["worker_wall"], tool["wall"])
            self.check_samples(self.out, rep, end)

    def test_divergence_and_grade_are_distinct(self):
        rows = self.record(stream("exit 2"), stream("echo TASK_COMPLETE"))
        rows[2]["rc"] = 0
        self.trace.write_text("".join(json.dumps(row) + "\n" for row in rows))
        grade = self.root / "check.sh"
        grade.write_text("exit 1\n")
        info, tool, end = self.run_replay("--check-script", str(grade))
        self.assertTrue(tool["rc_mismatch"])
        self.assertEqual(end["rc_mismatches"], 1)
        self.assertEqual(end["check"], "fail")
        self.assertEqual(end["status"], "complete")

    def test_legacy_trace_replays_without_optional_check(self):
        rows = self.record(stream("echo data > result.txt"), stream("echo TASK_COMPLETE"))
        keep = ["run_id", "type", "step", "git_init", "git_before", "cmd", "wall", "rc"]
        self.trace.write_text("".join(
            json.dumps({k: v for k, v in row.items() if k in keep}) + "\n" for row in rows))
        info, tool, end = self.run_replay()
        self.assertEqual(info["task_id"], "c1_t01")
        self.assertFalse(tool["rc_mismatch"])
        self.assertIsNone(end["check"])
        self.assertEqual(end["status"], "complete")

    def test_stream_failure_is_a_recorded_error(self):
        with self.assertRaisesRegex(RuntimeError, "without"):
            self.record(io.BytesIO(b""))
        end = read_rows(self.trace)[-1]
        self.assertEqual(end["status"], "error")
        self.check_samples(self.trace, 3, end)

    def test_timer_and_timeouts(self):
        with metrics.WorkerTimer(self.trace, "test", 0, 2, "tool") as timer:
            fields, out = metrics.run_tool("echo before; sleep 10 & wait", self.repo, 0.65)
        self.assertTrue(fields["timed_out"])
        self.assertEqual(fields["rc"], -9)
        self.assertIn("before", out)
        self.assertIn("TIMEOUT", out)
        rows = self.check_samples(self.trace, 0, timer.summary)
        self.assertGreaterEqual(len(rows), 2)
        self.assertEqual(rows[0]["phase"], "tool")
        self.assertAlmostEqual(rows[0]["interval_s"], 0.5, delta=0.2)

    def test_only_use_scoped_slurm_cgroup(self):
        with patch.object(metrics, "PROC", self.root), patch.object(metrics, "CGROUP", self.root), \
                patch.dict(os.environ, {"SLURM_JOB_ID": "20"}):
            (self.root / "self").mkdir()
            group = self.root / "job_20/step_batch"
            group.mkdir(parents=True)
            (self.root / "self/cgroup").write_text("0::/job_20/step_batch\n")
            (group / "cpu.stat").write_text("usage_usec 1250000\n")
            (group / "cpu.max").write_text("max 100000\n")
            (group.parent / "cpu.max").write_text("800000 100000\n")
            (group.parent / "memory.max").write_text("4294967296\n")
            clock = metrics.CPUClock()
            self.assertEqual(clock.source, "slurm_cgroup_v2")
            self.assertEqual(clock.read(), 1.25)
            self.assertEqual(metrics._limits(group), (8, 4294967296))
            (self.root / "self/cgroup").write_text("0::/\n")
            self.assertIsNone(metrics._dedicated_group())

    def test_shared_job_and_explicit_dedicated_worker(self):
        with patch.object(metrics, "PROC", self.root), patch.object(metrics, "CGROUP", self.root), \
                patch.dict(os.environ, {"SLURM_JOB_ID": "5", "STUDY_DEDICATED_CGROUP": "0",
                                        "STUDY_CPUS": "2"}):
            (self.root / "self").mkdir()
            (self.root / "self/cgroup").write_text("0::/job_5\n")
            group = self.root / "job_5"
            group.mkdir()
            (group / "cpu.stat").write_text("usage_usec 8000000\n")
            (group / "cpu.max").write_text("800000 100000\n")
            self.assertIsNone(metrics.CPUClock().group)
            info = metrics.worker_metadata()
            self.assertTrue(info["shared_allocation"])
            self.assertEqual(info["allocated_cpus"], 2)
            self.assertEqual(info["cpu_quota"], 8)
            del os.environ["SLURM_JOB_ID"]
            os.environ["STUDY_DEDICATED_CGROUP"] = "1"
            self.assertEqual(metrics.CPUClock().source, "cgroup_v2")

    def test_file_auth_not_exported(self):
        key_file = self.root / "key"
        key_file.write_text("file-token\n")
        with patch.dict(os.environ, {"STUDY_KEY_FILE": str(key_file)}):
            self.assertEqual(agent.headers()["Authorization"], "Bearer file-token")
            self.assertNotIn("STUDY_KEY_FILE", metrics.child_env())
            self.assertNotIn("OPENAI_API_KEY", metrics.child_env())

    def test_unix_relay_uses_no_credentials_and_preserves_http(self):
        def endpoint(body, status=b"200 OK"):
            sock = Mock()
            sock.makefile.return_value = io.BytesIO(
                b"HTTP/1.1 " + status + b"\r\nConnection: close\r\n\r\n" + body)
            return sock

        base = "http://localhost/v1"
        models = endpoint(b'{"data":[{"id":"test"}]}')
        chat = endpoint(stream("echo TASK_COMPLETE").read())
        failed = endpoint(b"", b"503 Unavailable")
        with patch.dict(os.environ, {"STUDY_PROXY_SOCKET": "/worker/socket",
                                     "STUDY_KEY_FILE": "/missing-secret"}), \
                patch("socket.socket", side_effect=[models, chat, failed]), \
                patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network call")):
            self.assertEqual(agent.get_model(base), "test")
            text, _, _, usage = agent.chat(base, "test", [], 0.7, 4096)
            self.assertIn("TASK_COMPLETE", text)
            self.assertEqual(usage["prompt_tokens"], 12)
            self.assertNotIn("STUDY_PROXY_SOCKET", metrics.child_env())
            with self.assertRaises(urllib.error.HTTPError) as error:
                agent.get_model(base)
            self.assertEqual(error.exception.code, 503)
            error.exception.close()
        for sock, path, timeout in [(models, b"GET /v1/models", 30),
                                    (chat, b"POST /v1/chat/completions", 1800)]:
            sock.connect.assert_called_once_with("/worker/socket")
            sock.settimeout.assert_called_once_with(timeout)
            raw = b"".join(call.args[0] for call in sock.sendall.call_args_list)
            self.assertTrue(raw.startswith(path + b" HTTP/1.1"))
            self.assertNotIn(b"authorization", raw.lower())

    def test_linux_descendant_ticks_including_waited_children(self):
        with patch.object(metrics, "PROC", self.root):
            for pid, child in [(1, 2), (2, 3)]:
                folder = self.root / str(pid) / "task" / str(pid)
                folder.mkdir(parents=True)
                (folder / "children").write_text(str(child))
                (self.root / str(child)).mkdir()
                (self.root / str(child) / "stat").write_text(
                    f"{child} (a tricky) name) S " + "0 " * 10 + "1 2 3 4 5")
            self.assertEqual(metrics._live_children(1), 20)

    def test_linux_child_exits_during_task_glob(self):
        # Path.glob is lazy. The task directory can disappear during iteration.
        def disappearing_tasks(error):
            yield self.root / "2/task/2/children"
            raise error

        children = self.root / "children"
        children.write_text("2 3")
        for pid in ("2", "3"):
            (self.root / pid).mkdir()
            (self.root / pid / "stat").write_text(f"{pid} (cmd) S " + "0 " * 10 + "1 2 3 4")
        for error in (FileNotFoundError, ProcessLookupError):
            scans = [[children], disappearing_tasks(error), []]
            with self.subTest(error=error), patch.object(metrics, "PROC", self.root), \
                    patch.object(Path, "glob", side_effect=scans):
                # Keep the exited child's observed ticks and count its sibling.
                self.assertEqual(metrics._live_children(1), 20)


if __name__ == "__main__":
    unittest.main()
