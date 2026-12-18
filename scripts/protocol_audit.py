#!/usr/bin/env python3
"""Write one diagnostic CSV row per recording from ROOT/runs, to stdout by default.

The harness logs "done" only for its accepted, single-block echo command. A
standalone TASK_COMPLETE line outside a code fence is a separate observation.
It can accompany a tool command or even a failed attempt. It does not establish
when the task was solved. Timings after that response count subsequent events
in trace order, including a tool dispatched from the same response. The sum of
model and tool durations excludes snapshot and orchestration time.

For v3, each accepted shell reply is timed once even when it contains multiple
blocks. Additional fields count blocks dispatched and multi-block actions.
Dispatch does not establish that every block ran to completion.

V4 records only the first accepted block. Rejected completion requests count
as format errors with a distinct reason, separate from malformed replies.
"""
import argparse
import csv
import json
import math
from pathlib import Path
import re
import sys


FIELDS = (
    "platform task run rep status grade total_wall_s llm_calls tool_steps "
    "format_errors zero_block_errors multi_block_errors done_step bare_responses "
    "first_bare_step first_bare_action llm_calls_after_bare tool_calls_after_bare "
    "llm_wall_after_bare_s tool_wall_after_bare_s llm_tool_wall_after_bare_s "
    "elapsed_after_bare_s"
).split()
V3_FIELDS = ["dispatched_blocks", "multi_block_tools"]
V4_FIELDS = ["blocked_completions", "verification_steps", "successful_verifications",
             "verification_wall_s"]
V4_CHECK = "npx vitest run && npm run build"


def has_bare_marker(response):
    """Match a whole line, ignoring surrounding whitespace and Markdown fences."""
    fence = None
    for line in response.splitlines():
        line = line.strip()
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = None
            continue
        opener = re.match(r"(`{3,}|~{3,})(.*)", line)
        if opener:
            marker, info = opener.groups()
            if marker[0] == "~" or "`" not in info:
                fence = marker
        elif line == "TASK_COMPLETE":
            return True
    return False


def action(event, v4=False):
    if event["type"] != "format_error":
        return event["type"]
    count = event["n_blocks"]
    if type(count) is not int or count < 0 or count == 1:
        raise ValueError("invalid format_error block count")
    if v4:
        if count or event.get("reason") not in (None, "verification_required"):
            raise ValueError("invalid v4 rejection")
        if event.get("reason") == "verification_required":
            return "verification_required"
    return "zero_blocks" if count == 0 else "multiple_blocks"


def seconds(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid duration")
    return value


def summarize(folder):
    with (folder / "trace.jsonl").open(encoding="utf-8") as stream:
        events = [json.loads(line) for line in stream if line.strip()]
    if not events or events[0]["type"] != "meta" or events[-1]["type"] != "end":
        raise ValueError("expected a complete recording")
    meta, end = events[0], events[-1]
    check = folder / "check.txt"
    grade = check.read_text(encoding="utf-8").strip() if check.is_file() else ""
    if grade not in ("pass", "fail", ""):
        raise ValueError("unknown acceptance grade")
    calls = [e for e in events if e["type"] == "llm"]
    v4 = meta.get("protocol") == "v4"
    outcomes = {e["step"]: action(e, v4) for e in events
                if e["type"] in ("format_error", "tool", "done")}
    errors = [action(e, v4) for e in events if e["type"] == "format_error"]
    markers = [i for i, e in enumerate(events)
               if e["type"] == "llm" and has_bare_marker(e["output"])]
    row = dict(platform=meta.get("platform"), task=meta.get("task_id", folder.name.split("__")[0]),
               run=folder.name, rep=meta.get("rep"), status=end["status"], grade=grade,
               total_wall_s=seconds(end["total_wall"]), llm_calls=len(calls),
               tool_steps=sum(e["type"] == "tool" for e in events),
               format_errors=len(errors), zero_block_errors=errors.count("zero_blocks"),
               multi_block_errors=errors.count("multiple_blocks"),
               done_step=next((e["step"] for e in events if e["type"] == "done"), None),
               bare_responses=len(markers))
    if meta.get("protocol") == "v3" or v4:
        counts = [e["n_blocks"] for e in events if e["type"] == "tool"]
        if any(type(n) is not int or n < 1 or (v4 and n != 1) for n in counts) or errors.count("multiple_blocks"):
            raise ValueError(f"invalid {meta['protocol']} block count")
        row.update(dispatched_blocks=sum(counts), multi_block_tools=sum(n > 1 for n in counts))
    if v4:
        checks = [e for e in events if e["type"] == "tool" and e["cmd"] == V4_CHECK]
        row.update(blocked_completions=errors.count("verification_required"),
                   verification_steps=len(checks),
                   successful_verifications=sum(e["rc"] == 0 and not e["timed_out"] for e in checks),
                   verification_wall_s=math.fsum(seconds(e["wall"]) for e in checks))
    if markers:
        first = events[markers[0]]
        later = events[markers[0] + 1:]
        llm = [seconds(e["wall"]) for e in later if e["type"] == "llm"]
        tools = [seconds(e["wall"]) for e in later if e["type"] == "tool"]
        row.update(first_bare_step=first["step"], first_bare_action=outcomes.get(first["step"]),
                   llm_calls_after_bare=len(llm), tool_calls_after_bare=len(tools),
                   llm_wall_after_bare_s=math.fsum(llm), tool_wall_after_bare_s=math.fsum(tools),
                   llm_tool_wall_after_bare_s=math.fsum(llm + tools))
        if "ts" in end and "ts" in first and end["ts"] >= first["ts"]:
            row["elapsed_after_bare_s"] = seconds(end["ts"] - first["ts"])
    return row


def audit(root):
    runs = root / "runs"
    if not runs.is_dir():
        raise ValueError(f"missing recording directory {runs}")
    rows = []
    for folder in sorted(runs.iterdir()):
        if folder.is_dir() and not folder.is_symlink():
            try:
                rows.append(summarize(folder))
            except (KeyError, ValueError, TypeError, OSError) as exc:
                raise ValueError(f"cannot audit {folder.name}: {exc}") from exc
    return rows


def write_csv(rows, stream):
    rows = list(rows)
    extra = V3_FIELDS if any("dispatched_blocks" in row for row in rows) else []
    if any("blocked_completions" in row for row in rows):
        extra = extra + V4_FIELDS
    writer = csv.DictWriter(stream, fieldnames=FIELDS + extra)
    writer.writeheader()
    writer.writerows(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path, help="New CSV path. Existing files are never replaced.")
    args = parser.parse_args(argv)
    try:
        rows = audit(args.root)
        if args.output:
            with args.output.open("x", newline="", encoding="utf-8") as stream:
                write_csv(rows, stream)
        else:
            write_csv(rows, sys.stdout)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
