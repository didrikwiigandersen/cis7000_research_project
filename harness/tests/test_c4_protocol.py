"""Offline checks of the third C4 prompt and the command sent to the replay log."""
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from harness import agent, experiment


def fence(command):
    return "```bash\n" + command + "\n```"


def condition(protocol):
    prompt = {"v1": agent.SYSTEM, "v2": experiment.V2, "v3": experiment.V3}[protocol]
    return dict(STUDY_ID="test", STUDY_PROTOCOL=protocol,
                STUDY_PROMPT_SHA256=experiment.digest(prompt))


class C4ProtocolTests(unittest.TestCase):
    def test_opt_in_and_frozen_prompt(self):
        self.assertEqual(experiment.digest(agent.SYSTEM),
                         "cea09c390aab69290073d0ecb853e80d18026bb659a89790cb780fef09946666")
        self.assertEqual(experiment.digest(experiment.V2),
                         "5277ccc4351f6e893e8e22204fd0b252be89719d31188a169a4969643c8b8799")
        with patch.dict(os.environ, {"STUDY_ID": ""}):
            self.assertEqual(agent.system_message(), agent.SYSTEM)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, condition("v3")):
            tasks = ["c4_t0%d" % i for i in range(1, 6)]
            spec = experiment.setup(tmp, "v3", experiment.schedule(tasks), experiment.V3)
            self.assertEqual(len(spec["slots"]), 15)
            self.assertEqual(experiment.read(tmp), spec)
            self.assertEqual(agent.system_message(), experiment.V3)
            os.environ["STUDY_PROMPT_SHA256"] = experiment.digest(experiment.V2)
            with self.assertRaises(ValueError):
                agent.system_message()
            (Path(tmp) / "prompt.txt").write_text("other")
            with self.assertRaises(ValueError):
                experiment.read(tmp)

    def test_only_complete_fences_in_order(self):
        script = "cat > example <<'EOF'\n  value: `ok`\nEOF"
        reply = ("I will edit one file.\n" + fence(script) +
                 "\nNow I will verify it.\n  ```sh \ncat example\n```\nTASK_COMPLETE")
        blocks = agent.parse_v3(reply.replace("\n", "\r\n"))
        self.assertEqual(blocks, [script, "cat example"])
        self.assertEqual(agent.v3_command(blocks), "set -e\n" + script + "\ncat example")
        self.assertEqual(agent.v3_command([script]), script)
        with self.assertRaises(ValueError):
            agent.v3_command([])

    def test_reject_entire_malformed_reply(self):
        valid = fence("pwd")
        invalid = [
            "", "TASK_COMPLETE", "echo TASK_COMPLETE", "I suggest running pwd",
            "```bash pwd```", "```bash\npwd```", "```\npwd\n```",
            "~~~bash\npwd\n~~~", "```python\nprint(42)\n```", fence("   "),
            fence("a\x00b"), fence("a\rb"), fence(valid), "```bash\npwd",
            valid + "\n```bash\necho unfinished", valid + "\n```", valid + "\n" + fence(""),
            valid + "\n```js\nignored()\n```", valid + "\n~~~sh\npwd\n~~~",
            valid + "\n" + fence(agent.COMPLETE), fence(agent.COMPLETE) + "\n" + valid,
        ]
        for response in invalid:
            with self.subTest(response=response):
                self.assertEqual(agent.parse_v3(response), [])

    def test_multiple_blocks_share_shell_and_propagate_failure(self):
        # Only these fixed test literals are evaluated. Never load recorded commands.
        cmd = agent.v3_command(["word=ready", 'echo "$word"', "false", "echo skipped"])
        result = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, env={})
        self.assertEqual(result.stdout, "ready\n")
        self.assertNotEqual(result.returncode, 0)

    def run_replies(self, protocol, replies):
        args = SimpleNamespace(base_url="unused", max_steps=len(replies), temperature=0.7,
                               max_tokens=4096, tool_timeout=600)
        events, timer = [], Mock()
        with patch.dict(os.environ, condition(protocol)), \
                patch.object(agent, "chat", side_effect=[(r, .1, .2, {}) for r in replies]), \
                patch.object(agent, "run_tool", side_effect=lambda *_: ({"rc": 0}, "ok")) as run, \
                patch.object(agent, "git_snapshot", return_value="after") as snapshot:
            status = agent.solve(args, lambda **row: events.append(row), timer,
                                 "model", "task", "repo", "before")
        self.assertEqual(status, "complete")
        self.assertEqual(events[-1], dict(type="done", step=len(replies)))
        return events, run, snapshot, timer

    def test_one_timed_action_and_snapshot_per_reply(self):
        check = "npx vitest run && npm run build"
        replies = [fence("pwd") + "\n```bash\nunclosed",
                   "First\n" + fence("one") + "\nThen\n" + fence("two"),
                   fence(check), fence(agent.COMPLETE)]
        events, run, snapshot, timer = self.run_replies("v3", replies)
        self.assertEqual(events[1], dict(type="format_error", step=1, n_blocks=0))
        tools = [e for e in events if e["type"] == "tool"]
        self.assertEqual([t["n_blocks"] for t in tools], [2, 1])
        self.assertEqual([t["cmd"] for t in tools], ["set -e\none\ntwo", check])
        self.assertEqual(run.call_args_list, [call(t["cmd"], "repo", 600) for t in tools])
        self.assertEqual(snapshot.call_args_list, [call("repo", "s2"), call("repo", "s3")])
        self.assertEqual(tools[0]["git_before"], "before")
        self.assertEqual(tools[0]["git_after"], tools[1]["git_before"])
        self.assertEqual([c for c in timer.mark.call_args_list if c.args[0] == "tool"],
                         [call("tool", 2), call("tool", 3)])

    def test_only_standalone_completion_ends_turn(self):
        mixed = fence("pwd") + "\n" + fence(agent.COMPLETE)
        replies = ["TASK_COMPLETE", mixed, fence("pwd\necho TASK_COMPLETE"),
                   fence(agent.COMPLETE)]
        events, run, _, _ = self.run_replies("v3", replies)
        self.assertEqual([e["type"] for e in events if e["type"] != "llm"],
                         ["format_error", "format_error", "tool", "done"])
        run.assert_called_once_with("pwd\necho TASK_COMPLETE", "repo", 600)

    def test_old_protocols_still_reject_multiple_blocks(self):
        for version in ("v1", "v2"):
            with self.subTest(protocol=version):
                events, run, _, _ = self.run_replies(version, [
                    fence("first") + "\n" + fence("second"), fence("pwd"), fence(agent.COMPLETE)])
                self.assertEqual(events[1], dict(type="format_error", step=1, n_blocks=2))
                self.assertNotIn("n_blocks", events[3])
                run.assert_called_once_with("pwd", "repo", 600)
