"""Offline C4 v4 tests with mocked language-model and shell responses."""
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from harness import agent, experiment


def block(cmd):
    return "```bash\n" + cmd + "\n```"


DONE = block("echo TASK_COMPLETE")
CHECK = block("npx vitest run && npm run build")


def condition(protocol="v4"):
    prompt = experiment.V4 if protocol == "v4" else experiment.V3
    return dict(STUDY_ID="test", STUDY_PROTOCOL=protocol,
                STUDY_PROMPT_SHA256=experiment.digest(prompt))


class C4V4Tests(unittest.TestCase):
    def session(self, replies, outcomes=(), protocol="v4"):
        args = SimpleNamespace(base_url="unused", max_steps=len(replies), temperature=.7,
                               max_tokens=4096, tool_timeout=600)
        events, histories, timer = [], [], Mock()

        def chat(base_url, model, messages, temperature, max_tokens):
            histories.append(deepcopy(messages))
            return replies[len(histories)-1], .03, 1.75, {"prompt_tokens": 17, "completion_tokens": 42}

        responses = [(dict(rc=rc, timed_out=timeout, wall=.45), out)
                     for rc, timeout, out in outcomes]
        with patch.dict(os.environ, condition(protocol)), \
                patch.object(agent, "chat", side_effect=chat), \
                patch.object(agent, "run_tool", side_effect=responses) as run, \
                patch.object(agent, "git_snapshot", side_effect=lambda _, step: step) as snapshot:
            status = agent.solve(args, lambda **row: events.append(row), timer,
                                 "model", "task", "repo", "s0")
        self.assertEqual(len(events), 2 * len(histories))
        for i, (llm, action) in enumerate(zip(events[::2], events[1::2]), 1):
            self.assertEqual(llm, dict(type="llm", step=i, wall=1.75, ttft=.03,
                                      prompt_tokens=17, completion_tokens=42, output=replies[i-1]))
            self.assertEqual(action["step"], i)
        tools = [e for e in events if e["type"] == "tool"]
        self.assertEqual(run.call_args_list, [call(t["cmd"], "repo", 600) for t in tools])
        self.assertEqual(snapshot.call_args_list, [call("repo", t["git_after"]) for t in tools])
        self.assertEqual([c for c in timer.mark.call_args_list if c.args[0] == "tool"],
                         [call("tool", t["step"]) for t in tools])
        return status, histories, events[1::2]

    def test_v4_prompt_selection_and_freeze(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, condition()):
            root = Path(tmp)
            slots = experiment.schedule(["c4_t0%d" % i for i in range(1, 6)])
            plan = experiment.setup(root, "v4", slots, experiment.V4)
            self.assertEqual(experiment.read(root), plan)
            self.assertEqual(agent.system_message(), experiment.V4)
            self.assertIn(CHECK, experiment.V4)
            self.assertIn(DONE, experiment.V4)
            self.assertEqual(len(plan["slots"]), 15)
            os.environ["STUDY_PROMPT_SHA256"] = experiment.digest(experiment.V3)
            with self.assertRaises(ValueError):
                agent.system_message()
            (root / "prompt.txt").write_text("altered")
            with self.assertRaises(ValueError):
                experiment.read(root)

    def test_ignore_everything_after_first_valid_block(self):
        script = "cat > file <<'END'\n  value = `test`\nEND"
        first = "Let's edit.\n  ```sh\n" + script + "\n``` "
        for extra in (DONE, CHECK, block("second"), "other\n```bash\nunfinished", "x\0"):
            with self.subTest(extra=extra):
                reply = (first + "\n" + extra).replace("\n", "\r\n")
                self.assertEqual(agent.parse_v4(reply), [script])

    def test_malformed_first_block_never_falls_through(self):
        for invalid in ("", "TASK_COMPLETE", "echo TASK_COMPLETE", "pwd", "```bash\npwd",
                        "```bash ls```", "```python\nprint()\n```", "```\npwd\n```",
                        block("  "), block("x\0y"), block("x\ry"), block(block("pwd")),
                        "~~~sh\npwd\n~~~"):
            with self.subTest(reply=invalid):
                self.assertEqual(agent.parse_v4(invalid), [])
                if "```" in invalid or "~~~" in invalid:
                    self.assertEqual(agent.parse_v4(invalid + "\n" + block("ignored")), [])

    def test_raw_response_logged_and_history_contains_only_executed_actions(self):
        reply = "I will edit.\n" + block("first") + "\nInvented result\n" + CHECK + "\n" + DONE
        status, history, actions = self.session(
            [reply, DONE, CHECK + "\n" + DONE, block('echo "TASK_COMPLETE"')],
            [(2, False, "actual error"), (0, False, "tests OK")])
        self.assertEqual(status, "complete")
        self.assertEqual([e["type"] for e in actions], ["tool", "format_error", "tool", "done"])
        self.assertEqual(actions[0], dict(type="tool", step=1, cmd="first", git_before="s0",
                                         git_after="s1", n_blocks=1, out_len=12, rc=2,
                                         timed_out=False, wall=.45))
        self.assertEqual(actions[1], dict(type="format_error", step=2, n_blocks=0,
                                         reason="verification_required"))
        self.assertEqual(actions[2]["git_before"], "s1")
        self.assertEqual(actions[2]["cmd"], agent.V4_CHECK)
        self.assertEqual(actions[2]["verification_output"], "tests OK")
        self.assertEqual(actions[2]["verification_sha256"], hashlib.sha256(b"tests OK").hexdigest())
        self.assertEqual(history[1][-2]["content"], block("first"))
        self.assertIn("exit code 2\nactual error", history[1][-1]["content"])
        self.assertNotIn("Invented result", str(history))
        self.assertIn(CHECK, history[2][-1]["content"])
        self.assertEqual([m["content"] for m in history[-1] if m["role"] == "assistant"],
                         [block("first"), CHECK])

    def test_no_automatic_checks_and_no_completion_on_failure(self):
        status, history, actions = self.session([DONE, "bad reply", CHECK, DONE],
                                                 [(1, False, "tests failed")])
        self.assertEqual(status, "max_steps")
        self.assertEqual(actions[0]["reason"], "verification_required")
        self.assertEqual(actions[1], dict(type="format_error", n_blocks=0, step=2))
        self.assertEqual(actions[2]["verification_output"], "tests failed")
        self.assertEqual(actions[3]["reason"], "verification_required")
        self.assertNotIn("bad reply", str(history))
        self.assertIn("tests failed", history[-1][-1]["content"])

    def test_success_invalidated_by_any_later_tool_but_not_format_error(self):
        for signal in ("echo TASK_COMPLETE", "echo 'TASK_COMPLETE'", 'echo\t"TASK_COMPLETE"'):
            with self.subTest(signal=signal):
                status, _, actions = self.session(
                    [CHECK, block("pwd"), block(signal), CHECK, "unfinished", block(signal)],
                    [(0, False, "ok")] * 3)
                self.assertEqual(status, "complete")
                self.assertEqual(actions[2]["reason"], "verification_required")
                self.assertEqual(actions[4]["type"], "format_error")
                self.assertEqual(actions[5], dict(type="done", step=6))

    def test_only_exact_check_qualifies_and_signal_must_be_standalone(self):
        for invalid, timeout in [(CHECK, True), (block(agent.V4_CHECK + " || true"), False),
                                 (block("echo TASK_COMPLETE\npwd"), False),
                                 (block("echo 'TASK_COMPLETE' && exit"), False),
                                 (block("npm run build"), False)]:
            with self.subTest(invalid=invalid):
                status, _, actions = self.session([invalid, DONE], [(0, timeout, "")])
                self.assertEqual(status, "max_steps")
                self.assertEqual(actions[0]["type"], "tool")
                self.assertEqual(actions[1]["reason"], "verification_required")
                self.assertEqual("verification_output" in actions[0], invalid == CHECK)

    def test_bounded_output_and_full_digest(self):
        out = "X" * 5000 + "middle omitted" + "Ω" * 5000
        bounded = out[:5000] + "\n...[truncated]...\n" + out[-5000:]
        _, histories, actions = self.session([CHECK, DONE], [(0, False, out)])
        self.assertEqual(actions[0]["out_len"], len(out))
        self.assertEqual(actions[0]["verification_output"], bounded)
        self.assertEqual(actions[0]["verification_sha256"], hashlib.sha256(out.encode()).hexdigest())
        self.assertIn(bounded, histories[1][-1]["content"])
        self.assertNotIn("middle omitted", str(histories))

    def test_v3_still_combines_actions_and_accepts_unverified_completion(self):
        self.assertEqual(experiment.digest(experiment.V3),
                         "2f8ffee64c5d554d2653ff864d8851c17a8dabba722e3ba8bfb54b4c53fc5028")
        reply = "Here we go\n" + block("first") + "\n" + block("second")
        status, histories, actions = self.session([reply, CHECK, DONE], [(0, False, "ok"),
                                                                          (1, False, "failed")], "v3")
        self.assertEqual(status, "complete")
        self.assertEqual(histories[1][-2]["content"], reply)
        self.assertEqual(histories[1][-1]["content"], "exit code 0\nok")
        self.assertEqual(actions[0]["cmd"], "set -e\nfirst\nsecond")
        self.assertEqual(actions[0]["n_blocks"], 2)
        self.assertNotIn("verification_sha256", actions[1])
        self.assertNotIn("verification_output", actions[1])
