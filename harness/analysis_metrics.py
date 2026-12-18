"""Classification and paired, task-balanced summaries of agent profiling runs."""
from collections import defaultdict
import re
import shlex
from statistics import mean, median

TASKS = tuple("c%d_t%02d" % (level, index) for level in range(1, 5) for index in range(1, 6))
CPUS = (1, 2, 4, 8, 16, 32, 64)
RECORD_CPUS = 8
RECORD_REPS = (1, 2, 3)
REPLAY_REPS = (0, 1, 2)


def _category(part):
    """Heuristic for a single simple command. Do not execute or expand shell input."""
    try:
        words = shlex.split(part, comments=True)
    except ValueError:
        return "mixed/unclassified"
    while words and (words[0] in {"time", "env", "command"} or
                     re.match(r"^[A-Za-z_]\w*=", words[0])):
        words.pop(0)
    if not words:
        return None
    exe = words[0].rsplit("/", 1)[-1]
    args = set(words[1:])
    if re.search(r'(?<![&\d])>{1,2}\s*(?!\s|/dev/null|&)', part):
        return "modification"
    if exe in {"pytest", "py.test", "vitest", "jest", "ctest", "tox", "nosetests"} or (
        exe in {"python", "python3", "uv", "npm", "pnpm", "yarn", "npx", "make",
                "cargo", "go", "cmake", "node"} and
        args.intersection({"test", "tests", "check", "pytest", "vitest", "jest", "unittest", "--test"})
    ):
        return "testing"
    if exe in {"pip", "pip3", "conda", "apt", "apt-get", "source", "export", "rustup"} or (
        exe in {"python", "python3", "npm", "pnpm", "yarn", "cargo", "uv"} and
        args.intersection({"install", "ci", "pip", "venv", "add", "fetch"})
    ):
        return "environment"
    if exe in {"make", "cmake", "gmake", "gcc", "g++", "clang", "clang++", "ninja",
               "configure", "autoreconf", "rustc", "cc", "c++"} or (
        exe in {"cargo", "npm", "pnpm", "yarn", "npx", "vite", "go"} and "build" in args
    ):
        return "build"
    if exe in {"sleep", "wait", "watch", "top", "ps", "pgrep"} or (exe == "tail" and "-f" in args):
        return "waiting"
    if exe in {"touch", "mv", "cp", "rm", "mkdir", "rmdir", "patch", "apply_patch",
               "tee", "chmod", "truncate", "ln"} or (
        exe in {"sed", "perl"} and any(re.match(r"^-[a-z]*i", arg) for arg in args)
    ) or re.search(r'\.(write_text|write_bytes|write|writelines)\s*\(', part):
        return "modification"
    if exe in {"ls", "pwd", "cd", "find", "tree", "cat", "head", "tail", "more", "less",
               "stat", "which", "file", "wc", "diff", "grep", "rg", "sed", "awk", "nl",
               "cut", "sort", "uniq", "du", "df", "readlink", "realpath", "nproc"} or (
        exe == "git" and args.intersection({"diff", "status", "log", "show", "ls-files", "grep"})
    ):
        return "inspection"
    if words[0].startswith(("./", "/")) or exe in {
        "python", "python3", "node", "ruby", "perl", "bash", "sh", "cargo", "npm", "npx",
        "curl", "wget", "jq", "echo", "printf", "go", "vite",
    }:
        return "execution"
    return "mixed/unclassified"


def category(cmd):
    """Assign the full measured block to one category, without inventing sub-timings."""
    if "<<" in cmd:  # Body lines are data or embedded script, not shell invocations.
        return _category(cmd) or "mixed/unclassified"
    parts = re.split(r"\n|&&|\|\||(?<![>])\||;", cmd)
    kinds = set(filter(None, map(_category, parts)))
    return kinds.pop() if len(kinds) == 1 else "mixed/unclassified"


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def utilization(cpu, wall, cores):
    return dict(active_cpus=ratio(cpu, wall), util_pct=ratio(100 * cpu, wall * cores),
                allocated_cpu_s=wall * cores)


METRICS = ("tool_wall tool_cpu active_cpus util_pct worker_cpu_pct allocated_cpu_s "
           "speedup efficiency estimated_total llm_wall total_wall tool_share_pct "
           "llm_share_pct prompt_tokens completion_tokens mean_ttft steps").split()
SUMMARY_FIELDS = ("stage scope platform level task run cores n_runs n_tasks n_pass "
                  "pass_rate_pct").split() + METRICS


def _groups(rows, keys):
    result = defaultdict(list)
    for row in rows:
        result[tuple(row[k] for k in keys)].append(row)
    return result


def _metric(rows, name, reducer=mean):
    values = [r[name] for r in rows if r.get(name) is not None]
    return reducer(values) if values else None


def _pair(record, cells, baseline, cores):
    """Compare paired medians within one fixed trajectory and one platform."""
    wall = median(r["tool_wall_total"] for r in cells)
    speedup = baseline / wall
    total = record["total_wall"] - record["tool_wall"] + wall
    row = dict(record, stage="replay", cores=cores, tool_wall=wall,
               tool_cpu=median(r["tool_cpu"] for r in cells),
               speedup=speedup, efficiency=speedup / cores, estimated_total=total,
               allocated_cpu_s=cores * wall, worker_cpu_pct=_metric(cells, "worker_cpu_pct", median),
               tool_share_pct=ratio(100 * wall, total),
               llm_share_pct=ratio(100 * record["llm_wall"], total))
    # Use time-weighted utilization over the three repeats, even if their durations differ.
    row["active_cpus"] = sum(r["tool_cpu"] for r in cells) / sum(r["tool_wall_total"] for r in cells)
    row["util_pct"] = 100 * row["active_cpus"] / cores
    return row


def _rollup(rows, scope, keys):
    """Counts are additive. All other metrics give each child row equal weight."""
    for key, group in sorted(_groups(rows, keys).items()):
        row = dict(zip(keys, key))
        row.update(scope=scope, n_tasks=1 if scope == "task" else len(group),
                   n_runs=sum(r["n_runs"] for r in group), n_pass=sum(r["n_pass"] for r in group))
        for metric in METRICS + ["pass_rate_pct"]:
            row[metric] = _metric(group, metric)
        yield row


def summarize(records, replays):
    """Retain every graded attempt. Restrict replay comparisons to complete pairs."""
    cells = _groups((r for r in replays if r["valid"]), ["platform", "run", "cores"])
    complete = {key: group for key, group in cells.items()
                if sorted(r["rep"] for r in group) == list(REPLAY_REPS)}
    runs = []
    for rec in records:
        if not rec["valid"]:
            continue
        passed = int(rec["check"] == "pass")
        row = dict(rec, scope="recording", n_runs=1, n_pass=passed, n_tasks=1,
                   pass_rate_pct=100 * passed)
        runs.append(row)
        key = (rec["platform"], rec["run"])
        if not rec["eligible"] or key + (1,) not in complete:
            continue
        baseline = median(x["tool_wall_total"] for x in complete[key + (1,)])
        for cores in CPUS:
            paired = complete.get(key + (cores,))
            if paired:
                runs.append(_pair(row, paired, baseline, cores))
    keys = ["platform", "stage", "cores"]
    tasks = list(_rollup(runs, "task", keys + ["level", "task"]))
    yield from runs
    yield from tasks
    yield from _rollup(tasks, "level", keys + ["level"])
    yield from _rollup(tasks, "overall", keys)
