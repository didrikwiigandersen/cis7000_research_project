#!/usr/bin/env python3
"""Minimal bash-only coding agent with per-event trace logging.

Talks to any OpenAI-compatible endpoint (SGLang). The original and v2
protocols accept one bash block. The opt-in v3 protocol can combine multiple
blocks into one timed action. V4 takes only the first block and gates completion
on an agent-requested test and build. A separate completion block ends a run.

Every LLM call and tool call is written as one JSON line to --trace.
Stdlib only (Python >= 3.8).
"""
import argparse
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

if __package__:
    from . import experiment
    from .metrics import WorkerTimer, child_env, run_tool, worker_metadata
else:
    import experiment
    from metrics import WorkerTimer, child_env, run_tool, worker_metadata

SYSTEM = """You are a software engineering agent working in a git repository (your current directory).
Each reply must contain EXACTLY ONE bash code block (```bash ... ```) with the command(s) to run next.
You will see the command's output. Work step by step: inspect files, edit them, run tests.
Edit files with shell tools (cat <<'EOF' > file, sed, python -c). There is no network access.
When the task is fully done and verified, reply with a block containing only: echo TASK_COMPLETE"""

BASH_RE = re.compile(r"```(?:bash|sh)\s*\n(.*?)```", re.S)
MAX_OUT = 10000
COMPLETE = "echo TASK_COMPLETE"
V3_FORMAT_ERROR = (
    "No commands ran. Use complete ```bash blocks with each fence on its own line. "
    "Use shorter replies for long files. Send echo TASK_COMPLETE separately after verification."
)
V4_CHECK = "npx vitest run && npm run build"
V4_COMPLETE = re.compile(r"""echo[ \t]+(?:TASK_COMPLETE|'TASK_COMPLETE'|"TASK_COMPLETE")""")
V4_FORMAT_ERROR = (
    "No command ran. Send just the next action in a single complete ```bash block. "
    "Put each fence on its own line and wait for the result."
)
V4_CHECK_REQUIRED = (
    "Completion declined. No commands ran. Write and keep your app tests, then send "
    "this exact action by itself and wait for the result:\n```bash\n" + V4_CHECK + "\n```"
)


def parse_v3(text):
    """Collect only complete shell fences. Never dispatch a prefix of a broken reply."""
    text = text.replace("\r\n", "\n")
    if "\r" in text or "\0" in text:
        return []
    blocks = []
    body = None
    for line in text.split("\n"):
        marker = line.strip(" \t")
        if body is None and marker in ("```bash", "```sh"):
            body = []
        elif body is not None and marker == "```":
            block = "\n".join(body).strip()
            if not block:
                return []
            blocks.append(block)
            body = None
        elif "```" in line or marker.startswith("~~~"):
            return []
        elif body is not None:
            body.append(line)
        # Ignore prose outside the fenced commands.
    if body is not None or (len(blocks) > 1 and COMPLETE in blocks):
        return []
    return blocks


def v3_command(blocks):
    """The single script passed to run_tool and saved verbatim for replay."""
    if not blocks:
        raise ValueError("no valid shell blocks")
    if len(blocks) == 1:
        return blocks[0]
    # Keep one shell and prevent a later successful block masking a failed edit.
    return "set -e\n" + "\n".join(blocks)


def parse_v4(text):
    """Take one complete first shell block. Later text is never considered."""
    body = None
    for line in text.replace("\r\n", "\n").split("\n"):
        if "\r" in line or "\0" in line:
            return []
        marker = line.strip(" \t")
        if body is None and marker in ("```bash", "```sh"):
            body = []
        elif body is not None and marker == "```":
            command = "\n".join(body).strip()
            return [command] if command else []
        elif "```" in line or marker.startswith("~~~"):
            return []
        elif body is not None:
            body.append(line)
    return []


def bounded_output(out):
    if len(out) <= MAX_OUT:
        return out
    return out[:MAX_OUT // 2] + "\n...[truncated]...\n" + out[-MAX_OUT // 2:]


def now():
    return time.perf_counter()


def sh(cmd, cwd):
    return subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True,
                          env=child_env(), check=True).stdout.strip()


def git_snapshot(repo, label):
    sh("git add -A && git commit -qm %s --allow-empty --no-verify" % label, repo)
    return sh("git rev-parse HEAD", repo)


def headers():
    if os.environ.get("STUDY_PROXY_SOCKET"):
        # The relay authenticates upstream. No credentials inside this worker.
        return {"Content-Type": "application/json"}
    key_file = os.environ.get("STUDY_KEY_FILE")
    if key_file:
        key = Path(key_file).read_text().strip()
        if not key:
            raise ValueError("empty STUDY_KEY_FILE")
    else:
        key = os.environ.get("OPENAI_API_KEY") or "EMPTY"
    return {"Content-Type": "application/json", "Authorization": "Bearer " + key}


@contextmanager
def open_endpoint(req, timeout):
    """Use the worker's optional local HTTP relay, without changing global URL handling."""
    relay = os.environ.get("STUDY_PROXY_SOCKET")
    if not relay:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            yield response
        return

    conn = http.client.HTTPConnection(req.host, timeout=timeout)
    try:
        conn.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.sock.settimeout(timeout)
        conn.sock.connect(relay)
        conn.request(req.get_method(), req.selector, body=req.data, headers=dict(req.header_items()))
        with conn.getresponse() as response:
            if not 200 <= response.status < 300:
                raise urllib.error.HTTPError(req.full_url, response.status, response.reason,
                                             response.headers, None)
            yield response
    finally:
        conn.close()


def get_model(base):
    req = urllib.request.Request(base + "/models", headers=headers())
    with open_endpoint(req, timeout=30) as r:
        return json.load(r)["data"][0]["id"]


def chat(base, model, messages, temperature, max_tokens):
    """Streaming chat call. Returns (text, ttft, wall, usage)."""
    body = {"model": model, "messages": messages, "temperature": temperature,
            "max_tokens": max_tokens, "stream": True,
            "stream_options": {"include_usage": True}}
    req = urllib.request.Request(base + "/chat/completions", data=json.dumps(body).encode(),
                                 headers=headers())
    t0 = now(); ttft = None; parts = []; usage = {}
    with open_endpoint(req, timeout=1800) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            obj = json.loads(data)
            if "error" in obj:
                raise RuntimeError("model server returned a stream error")
            if obj.get("usage"):
                usage = obj["usage"]
            for ch in obj.get("choices") or []:
                piece = (ch.get("delta") or {}).get("content") or ""
                if piece:
                    if ttft is None:
                        ttft = now() - t0
                    parts.append(piece)
        else:
            raise RuntimeError("model stream ended without [DONE]")
    return "".join(parts), ttft, now() - t0, usage


def system_message():
    meta = experiment.metadata()
    prompts = {"v2": experiment.V2, "v3": experiment.V3, "v4": experiment.V4}
    content = prompts.get(meta.get("protocol"), SYSTEM)
    if meta and experiment.digest(content) != meta["prompt_sha256"]:
        raise ValueError("system prompt differs from frozen experiment")
    return content


def solve(a, emit, timer, model, task, repo, head):
    protocol = experiment.metadata().get("protocol")
    v3, v4 = protocol == "v3", protocol == "v4"
    verified = False
    messages = [{"role": "system", "content": system_message()},
                {"role": "user", "content": "Task:\n" + task}]
    for step in range(1, a.max_steps + 1):
        timer.mark("llm", step)
        text, ttft, wall, usage = chat(a.base_url, model, messages, a.temperature, a.max_tokens)
        emit(type="llm", step=step, wall=wall, ttft=ttft,
             prompt_tokens=usage.get("prompt_tokens"),
             completion_tokens=usage.get("completion_tokens"), output=text)
        if v4:
            # Keep the raw generation and wall time above, but never feed the
            # model its own predictions about commands that have not run.
            blocks = parse_v4(text)
            if not blocks:
                messages[-1]["content"] += "\n\n" + V4_FORMAT_ERROR
                emit(type="format_error", step=step, n_blocks=0)
                continue
            cmd = blocks[0]
            done = V4_COMPLETE.fullmatch(cmd) is not None
            if done and not verified:
                messages[-1]["content"] += "\n\n" + V4_CHECK_REQUIRED
                emit(type="format_error", step=step, n_blocks=0, reason="verification_required")
                continue
            messages.append({"role": "assistant", "content": "```bash\n" + cmd + "\n```"})
        else:
            messages.append({"role": "assistant", "content": text})
            blocks = parse_v3(text) if v3 else BASH_RE.findall(text)
            if not blocks or (not v3 and len(blocks) != 1):
                feedback = V3_FORMAT_ERROR if v3 else "Format error: reply with exactly one ```bash block."
                messages.append({"role": "user", "content": feedback})
                emit(type="format_error", step=step, n_blocks=len(blocks))
                continue
            cmd = v3_command(blocks) if v3 else blocks[0].strip()
            done = cmd == COMPLETE
        if done:
            emit(type="done", step=step)
            return "complete"

        before = head
        timer.mark("tool", step)
        fields, out = run_tool(cmd, repo, a.tool_timeout)
        timer.mark("snapshot", step)
        head = git_snapshot(repo, "s%d" % step)
        if v3 or v4:
            fields["n_blocks"] = len(blocks)
        if v4:
            verified = cmd == V4_CHECK and fields["rc"] == 0 and not fields["timed_out"]
            if cmd == V4_CHECK:
                fields.update(verification_output=bounded_output(out),
                              verification_sha256=experiment.digest(out))
        emit(type="tool", step=step, cmd=cmd, git_before=before, git_after=head,
             out_len=len(out), **fields)
        feedback = "exit code %d\n%s" % (fields["rc"], bounded_output(out))
        if v4:
            feedback = "Only the first block ran. Actual " + feedback
            if verified:
                feedback += "\n\nCheck succeeded. If the task is complete, send only:\n```bash\necho TASK_COMPLETE\n```"
            else:
                feedback += "\n\nChoose the next action from this result. Send one bash block and wait."
        messages.append({"role": "user", "content": feedback})
    return "max_steps"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True, help="path to task.md")
    ap.add_argument("--repo", required=True, help="working repo (will be git-initialised)")
    ap.add_argument("--trace", required=True, help="output JSONL")
    ap.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL"))
    ap.add_argument("--model", default=os.environ.get("MODEL"))
    ap.add_argument("--temperature", type=float, default=float(os.environ.get("AGENT_TEMPERATURE", 0.7)))
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("--tool-timeout", type=int, default=600)
    ap.add_argument("--run-id", default=os.environ.get("RUN_ID", "local"))
    a = ap.parse_args()
    if not a.base_url and os.environ.get("STUDY_PROXY_SOCKET"):
        a.base_url = "http://localhost/v1"
    if not a.base_url:
        sys.exit("need --base-url or OPENAI_BASE_URL")
    repo = os.path.abspath(a.repo)
    rep = os.environ.get("REP", "")
    rep = int(rep) if rep.isdigit() else None
    info = worker_metadata()
    timer = WorkerTimer(a.trace, a.run_id, rep, info["cores"], "llm")
    with open(a.trace, "a", buffering=1) as log:
        def emit(**kw):
            kw.update(run_id=a.run_id, ts=time.time())
            log.write(json.dumps(kw) + "\n")

        model, head = a.model, None
        meta = dict(type="meta", task=a.task, task_id=Path(a.task).resolve().parent.name,
                    temperature=a.temperature, rep=rep, max_steps=a.max_steps,
                    max_tokens=a.max_tokens, tool_timeout=a.tool_timeout, **experiment.metadata(), **info)
        try:
            try:
                model = a.model or get_model(a.base_url)
                task = Path(a.task).read_text()
                if not os.path.isdir(os.path.join(repo, ".git")):
                    sh("git init -q && git config user.email agent@x && git config user.name agent", repo)
                head = git_snapshot(repo, "s0")
            finally:
                emit(model=model, git_init=head, **meta)
            with timer:
                status = solve(a, emit, timer, model, task, repo, head)
        except Exception as exc:
            emit(type="end", status="error", error=type(exc).__name__,
                 total_wall=timer.summary.get("worker_wall", 0), **timer.summary)
            raise
        emit(type="end", status=status, total_wall=timer.summary["worker_wall"], **timer.summary)
    print(status)


if __name__ == "__main__":
    main()
