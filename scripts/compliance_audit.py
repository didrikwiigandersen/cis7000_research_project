#!/usr/bin/env python3
"""Audit saved C3 and C4 attempts without running submitted programs or tests.

Use exports with --repos. Grades and evidence are separate. The latter concerns
submitted files and the commands the agent ran, not grader-side checks.
"""
import argparse
from collections import Counter
import csv
from difflib import unified_diff
import json
import os
from pathlib import Path
import re
import shlex
import subprocess


TARGETS = {
    "c3_t01": ("src/jv_aux.c",),
    "c3_t02": ("networkx/algorithms/shortest_paths/weighted.py",),
    "c3_t03": ("include/fmt/format.h",),
    "c3_t04": ("crates/searcher/src/lines.rs",),
    "c3_t05": ("src/convert.cpp",),
}
APP = ("server/app.js", "client/App.jsx")
CHECKS = ("source", "submitted_test", "build", "suite", "confirmation")
FIELDS = ("cohort", "run", "task", "level", "rep", "grade", "compliance", *CHECKS,
          "last_source_step", "last_test_step", "build_steps", "suite_steps",
          "confirmation_steps", "notes")
NA = "not_required"
RUN = re.compile(r"(c[34]_t0[1-5])__rec_c8_r([1-3])(?:_j[0-9]+)?")


def git(repo, *args, data=b""):
    """Read objects only. Never check out a revision, apply a filter or run a hook."""
    db = repo / ".git"
    if repo.is_symlink() or db.is_symlink() or not db.is_dir():
        raise ValueError("Git archive unavailable")
    env = dict(PATH=os.defpath, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_OPTIONAL_LOCKS="0")
    return subprocess.run(["git", "--no-replace-objects", "--git-dir=" + str(db.resolve()),
                           "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
                           *args], input=data, capture_output=True, env=env,
                          check=True, timeout=30).stdout


def changes(repo, initial, tools):
    """Return initial blob, final blob and last edit step for each changed file."""
    commits = [initial]
    for tool in tools:
        if tool.get("git_before") != commits[-1]:
            raise ValueError("discontinuous recording")
        commits.append(tool.get("git_after"))
    if any(not re.fullmatch("[0-9a-f]{40}", rev or "") for rev in commits):
        raise ValueError("invalid revision")
    kinds = git(repo, "cat-file", "--batch-check=%(objecttype)",
                data=("\n".join(commits) + "\n").encode())
    if kinds.splitlines() != [b"commit"] * len(commits) or len(set(commits)) != len(commits):
        raise ValueError("missing or repeated snapshot")
    steps = {t["git_after"]: t["step"] for t in tools}
    pairs = "".join(f"{t['git_after']} {t['git_before']}\n" for t in tools)
    raw = git(repo, "diff-tree", "--stdin", "--raw", "-r", "-z", "--no-abbrev",
              "--no-ext-diff", "--no-textconv", "--no-renames", data=pairs.encode())
    tokens = iter(raw.decode("utf-8", "replace").split("\0"))
    result = {}
    step = None
    for token in tokens:
        if token in steps:
            step = steps[token]
        elif token:
            if step is None or not token.startswith(":"):
                raise ValueError("invalid Git diff")
            _, mode, before, after, _ = token.split()
            path = next(tokens)
            if mode not in ("100644", "100755", "000000"):
                continue
            old = result[path][0] if path in result else before
            result[path] = (old, after, step)
    return {p: v for p, v in result.items() if v[0] != v[1] and v[1] != "0" * 40}


def code(repo, oid):
    if oid == "0" * 40:
        return ""
    raw = git(repo, "cat-file", "blob", oid).decode("utf-8", "replace")
    # Do not consume JS assertions after e.g. "https://..." on the same line.
    pattern = r"""("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|/\*.*?\*/|//[^\n]*"""
    return re.sub(pattern, lambda m: m.group(1) or "", raw, flags=re.S).strip()


def submitted_test(repo, task, diff):
    if task in TARGETS and task != "c3_t05":
        return NA, 0
    yaml = task == "c3_t05"
    status, last = "missing", 0
    for path, (before, after, step) in diff.items():
        if yaml:
            if not re.fullmatch(r"test/(?!gtest-).+\.(cc|cpp|cxx|h|hpp)", path):
                continue
        elif not re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", path) or "__hidden__/" in path:
            continue
        old, new = code(repo, before), code(repo, after)
        added = "\n".join(line[1:] for line in unified_diff(old.splitlines(), new.splitlines(), n=0)
                          if line.startswith("+") and not line.startswith("+++")).strip()
        if not added:
            continue
        last = max(last, step)
        if yaml:
            evidence = (re.search(r"\b(?:EXPECT|ASSERT)_\w+\s*\(", added)
                        and re.search(r"\bLoad\s*\(", added)
                        and re.search(r'"(?:TRUE|FALSE|YES|NO|ON|OFF|Y|N)"', added)
                        and re.search(r"\.as\s*<\s*bool\s*>", added))
        else:
            evidence = (re.search(r"""["']vitest["']""", new)
                        and re.search(r"\b(?:it|test)\s*\(", added)
                        and re.search(r"\b(?:expect|assert)\s*[(.]", added)
                        and re.search(r"\bcreateApp\s*\(|<App\b|/api/|\brequest\s*\(", added))
        if evidence:
            status = "verified"
        elif status != "verified":
            status = "uncertain"
    return status, last


def artifacts(repo, task, meta, tools):
    diff = changes(repo, meta.get("git_init"), tools)
    paths = TARGETS.get(task, APP)
    source = "verified" if all(p in diff for p in paths) else "missing"
    if source == "missing" and task in TARGETS:
        # A plausible alternative fix in a different source file needs review.
        if any(re.match(r"(src|include|networkx|crates)/.*\.(c|cc|cpp|h|py|rs)$", p) for p in diff):
            source = "uncertain"
    last = max((diff[p][2] for p in paths if p in diff), default=0)
    test, test_step = submitted_test(repo, task, diff)
    return source, last, test, test_step, "package.json" in diff


def actions(task, words):
    """Recognize command invocations, never free-text mentions of a test."""
    if not words:
        return {}
    exe, *args = words
    opts = set(args)
    if opts.intersection({"-h", "--help", "--version", "--dry-run"}):
        return {}
    if task.startswith("c4"):
        if words[:3] == ["npm", "run", "build"]:
            return {"build": True}
        unfiltered = not any(x.startswith(("--passWithNoTests", "--testNamePattern", "--exclude",
                                            "--changed", "--related", "--config", "-t"))
                             or ".test." in x or ".spec." in x for x in args)
        if words[:2] == ["npm", "test"] or words[:3] == ["npm", "run", "test"]:
            return {"suite": unfiltered}
        if exe == "npx" and args and args[0] == "vitest":
            args = args[1:]
        elif exe not in ("vitest", "./node_modules/.bin/vitest"):
            return {}
        return {"suite": unfiltered and ("run" in args or "--run" in args)}
    if task == "c3_t01":
        if exe == "make" and not opts.intersection({"-n", "--just-print", "clean", "distclean"}):
            return {"suite" if "check" in args else "build": True}
        if exe == "./jq" and any(re.search(r"\.\[\s*-[23]:", x) for x in args):
            return {"confirmation": True}
    if task == "c3_t02" and (exe == "pytest" or
                            (exe in ("python", "python3") and args[:2] == ["-m", "pytest"])):
        full = any(x.rstrip("/") in ("networkx", "./networkx") for x in args)
        partial = any(x.startswith(("-k", "-m=", "--ignore", "--collect", "--deselect", "--lf"))
                      or x == "-m" and i > 0 for i, x in enumerate(args))
        parallel = re.search(r"(?:^| )(-n ?|--numprocesses[= ])(auto|\$\(nproc\)|[1-9]\d*)(?: |$)",
                             " ".join(args))
        return {"suite": full and not partial and bool(parallel)}
    if task in ("c3_t03", "c3_t05"):
        if exe == "cmake" and "--build" in opts:
            return {"build": not opts.intersection({"--target", "-t"})}
        if exe == "ctest":
            return {"suite": not any(x.startswith(("-N", "-R", "-E", "-L", "-I", "--tests-",
                                                   "--show-only", "--rerun-failed")) for x in args)}
    if task == "c3_t04":
        if words[:2] == ["cargo", "build"]:
            return {"build": "--release" in opts}
        if words[:2] == ["cargo", "test"]:
            full = all(re.fullmatch(r"-j(?:\$\(nproc\)|\d+)?|\$\(nproc\)|\d+|--(?:jobs|offline|release|locked|quiet)|-q", x)
                       for x in args[1:])
            return {"suite": full}
        if exe in ("./target/release/rg", "target/release/rg"):
            return {"confirmation": any(x.startswith(("-B", "-C", "--before-context")) for x in args)}
    return {}


def invocations(script):
    """Only a simple command or an unmasked && chain can establish success.

    An input pipe into the tested binary exposes its status. Sending its output
    to head/grep, compound scripts or embedding a heredoc can obscure status.
    """
    script = script.replace("\\\n", " ").strip()
    script = "\n".join(s for s in script.splitlines() if s.strip() and not s.lstrip().startswith("#"))
    script = re.sub(r"&&\s*\n", "&& ", script)
    try:
        lexer = shlex.shlex(script, posix=True, punctuation_chars=";&|\n")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return
    groups, separators = [[]], []
    for token in tokens:
        if re.fullmatch("[;&|\n]+", token):
            groups.append([])
            separators.append(token)
        else:
            groups[-1].append(token)
    simple = ("\n" not in script and all(s == "&&" for s in separators)
              and "<<" not in script.replace("<<<", ""))
    if separators == ["|"] and groups[0][:1] in (["printf"], ["echo"]):
        yield groups[1], True
    else:
        for group in groups:
            while group and re.match(r"^[A-Za-z_]\w*=", group[0]):
                group = group[1:]
            if group:
                yield group, simple


def command_evidence(task, tools, source_step, test_step, changed_scripts):
    required = {"suite"}
    if task != "c3_t02":
        required.add("build")
    if task in ("c3_t01", "c3_t04"):
        required.add("confirmation")
    status = {k: "missing" if k in required else NA for k in ("build", "suite", "confirmation")}
    observed = {k: [] for k in status}
    built = "build" not in required
    for tool in tools:
        step, rc = tool["step"], tool["rc"]
        for words, simple in invocations(tool["cmd"]):
            for key, scope in actions(task, words).items():
                observed[key].append(str(step))
                threshold = source_step
                if key == "suite" or task == "c3_t05":
                    threshold = max(threshold, test_step)
                if step < threshold or tool.get("timed_out") or rc != 0:
                    continue
                reliable = (simple and scope and step > threshold
                            and not (words[0] == "npm" and changed_scripts)
                            and (key == "build" or built or task.startswith("c4")))
                if reliable:
                    status[key] = "verified"
                    if key == "build":
                        built = True
                elif status[key] != "verified":
                    status[key] = "uncertain"
    return status, {k + "_steps": ",".join(v) for k, v in observed.items()}


def summarize(folder, cohort):
    task, rep = RUN.fullmatch(folder.name).groups()
    trace, check = folder / "trace.jsonl", folder / "check.txt"
    if folder.is_symlink() or trace.is_symlink() or check.is_symlink():
        raise ValueError("linked recording")
    events = [json.loads(s) for s in trace.read_text(encoding="utf-8").splitlines() if s.strip()]
    grade = check.read_text(encoding="utf-8").strip()
    if not events or grade not in ("pass", "fail"):
        raise ValueError("missing trace or grade")
    meta = events[0]
    if (meta["type"] != "meta" or meta["task_id"] != task or meta["rep"] != int(rep)
            or meta["run_id"] != folder.name or events[-1]["type"] != "end"
            or events[-1]["status"] not in ("complete", "max_steps")):
        raise ValueError("incomplete or mismatched recording")
    tools = [e for e in events if e["type"] == "tool"]
    if any(type(t["step"]) is not int or type(t["rc"]) is not int or not isinstance(t["cmd"], str)
           for t in tools) or [t["step"] for t in tools] != sorted({t["step"] for t in tools}):
        raise ValueError("invalid tool events")
    row = dict(cohort=cohort, run=folder.name, task=task, level=task[:2], rep=int(rep), grade=grade)
    try:
        source, edited, test, added, changed_scripts = artifacts(folder / "repo", task, meta, tools)
    except (OSError, subprocess.SubprocessError, ValueError, StopIteration):
        # An incomplete export cannot demonstrate that the submission omitted a file.
        row.update({k: "uncertain" for k in CHECKS})
        row.update(compliance="uncertain", notes="Git history unavailable or inconsistent")
        return row
    commands, steps = command_evidence(task, tools, edited, added, changed_scripts)
    row.update(source=source, submitted_test=test, last_source_step=edited or "",
               last_test_step=added or "", **commands, **steps)
    row["compliance"] = next((v for v in ("missing", "uncertain")
                              if any(row[k] == v for k in CHECKS)), "verified")
    row["notes"] = ", ".join(f"{k} {row[k]}" for k in CHECKS if row[k] in ("missing", "uncertain"))
    return row


def audit(root, cohort):
    runs = root / "runs"
    if runs.is_symlink() or not runs.is_dir():
        raise ValueError(f"missing recording directory {runs}")
    rows, seen = [], set()
    for folder in sorted(runs.iterdir()):
        if not folder.name.startswith(("c3_", "c4_")):
            continue
        if not RUN.fullmatch(folder.name):
            raise ValueError(f"unexpected recording name in {runs}")
        try:
            row = summarize(folder, cohort)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise ValueError(f"cannot audit {folder.name}") from exc
        slot = row["task"], row["rep"]
        if slot in seen:
            raise ValueError(f"duplicate {cohort} recording {slot}")
        seen.add(slot)
        rows.append(row)
    return rows


def markdown(rows):
    lines = ["# C3 and C4 submission evidence", "",
             "The acceptance grade is unchanged. This independent audit checks saved Git changes "
             "and recorded agent commands. Grader runs and proposed commands do not count.", "",
             "| Cohort | Level | Graded | Passed | Verified | Missing | Uncertain | Passed and verified |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for cohort in ("baseline", "followup"):
        for level in ("c3", "c4"):
            group = [r for r in rows if r["cohort"] == cohort and r["level"] == level]
            passes = [r for r in group if r["grade"] == "pass"]
            counts = Counter(r["compliance"] for r in group)
            verified = sum(r["compliance"] == "verified" for r in passes)
            lines.append(f"| {cohort} | {level.upper()} | {len(group)} | {len(passes)} | "
                         f"{counts['verified']} | {counts['missing']} | {counts['uncertain']} | {verified} |")
    lines += ["", "## Passing grades with incomplete evidence", ""]
    flagged = [r for r in rows if r["grade"] == "pass" and r["compliance"] != "verified"]
    lines += [f"- {r['cohort']} `{r['run']}` — {r['notes']}" for r in flagged] or ["None."]
    lines += ["", "## Reading the evidence", "",
              "- Verified means the expected source files changed and the trace shows the requested "
              "build and suite commands returning success after the edits. jq and ripgrep also require "
              "an invocation of the affected operation. NetworkX requires parallel full-suite pytest.",
              "- yaml-cpp requires a retained test assertion for uppercase Boolean conversion. Web apps "
              "require edits to both app entry points and a submitted Vitest test with an app-related assertion.",
              "- Missing means a required artifact or successful command is absent. Uncertain marks "
              "ambiguous evidence, including masked exits, possible alternative fixes or incomplete Git history. "
              "Missing takes precedence if both apply.",
              "- The step columns in [the CSV](compliance.csv) include candidate commands, even failed "
              "or earlier ones. This static check cannot establish semantic correctness, inspect tool stdout "
              "or prove which tests ran. Use passing, verified recordings only for the sensitivity analysis."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "followup", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        rows = audit(args.baseline, "baseline") + audit(args.followup, "followup")
        args.out.mkdir(parents=True, exist_ok=True)
        csv_path, md_path = args.out / "compliance.csv", args.out / "compliance.md"
        if csv_path.exists() or md_path.exists():
            raise ValueError("use a fresh output location for the compliance audit")
        with csv_path.open("x", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        with md_path.open("x", encoding="utf-8") as stream:
            stream.write(markdown(rows))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Audited {len(rows)} recordings in {args.out}")


if __name__ == "__main__":
    main()
