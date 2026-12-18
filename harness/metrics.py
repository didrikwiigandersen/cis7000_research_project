"""Shared, stdlib-only worker accounting for live runs and replays."""
import json
import os
import platform
import resource
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path


SAMPLE_PERIOD = 0.5
PROC = Path("/proc")
CGROUP = Path("/sys/fs/cgroup")


def _read(path):
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


def _cgroup():
    """Current v2 group. Limits apply even if CPU accounting is shared."""
    for line in _read(PROC / "self/cgroup").splitlines():
        if line.startswith("0::/"):
            path = Path(line[4:])
            if not path.is_absolute() and ".." not in path.parts:
                return CGROUP / path
    return None


def _dedicated_group():
    """Never attribute a shared host or multiworker job's CPU to one worker."""
    group = _cgroup()
    dedicated = os.environ.get("STUDY_DEDICATED_CGROUP")
    job = os.environ.get("SLURM_JOB_ID")
    # A cgroup namespace may report 0::/ while /sys/fs/cgroup is a read-only
    # bind of the host hierarchy. Even an explicitly dedicated job must prove
    # that the visible counter belongs to its allocation.
    if group is None or group == CGROUP or dedicated not in (None, "1"):
        return None
    if job is not None:
        scoped = job.isdigit() and f"job_{job}" in group.relative_to(CGROUP).parts
        return group if scoped else None
    return group if dedicated == "1" else None


def _limits(group):
    """The batch step can inherit tighter CPU and memory limits from its job."""
    quotas, memory = [], []
    while group and (group == CGROUP or CGROUP in group.parents):
        cpu = _read(group / "cpu.max").split()
        if len(cpu) == 2 and cpu[0].isdigit() and cpu[1].isdigit() and int(cpu[1]) > 0:
            quotas.append(int(cpu[0]) / int(cpu[1]))
        size = _read(group / "memory.max")
        if size.isdigit():
            memory.append(int(size))
        group = group.parent
    return min(quotas, default=None), min(memory, default=None)


def _topology(cpus):
    """Count physical cores in the worker's affinity mask, not the whole host."""
    cores, sockets, nodes = set(), set(), set()
    for cpu in cpus:
        root = Path("/sys/devices/system/cpu/cpu%d" % cpu)
        socket = _read(root / "topology/physical_package_id")
        core = _read(root / "topology/core_id")
        if not (socket and core):
            cores.clear()
            sockets.clear()
            nodes.clear()
            break
        cores.add((socket, core))
        sockets.add(socket)
        nodes.update(p.name for p in root.glob("node[0-9]*"))
    model = next((s.split(":", 1)[1].strip()
                  for s in _read(PROC / "cpuinfo").splitlines()
                  if s.startswith("model name") and ":" in s), None)
    return dict(cpu_model=model, physical_cores=len(cores) or None,
                sockets=len(sockets) or None, numa_nodes=len(nodes) or None,
                threads_per_core=len(cpus) / len(cores) if cores else None)


def worker_metadata():
    cpus = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else []
    n = len(cpus) or os.cpu_count() or 1
    slurm = os.environ.get("SLURM_CPUS_PER_TASK")
    requested = os.environ.get("STUDY_CPUS") or slurm
    quota, memory = _limits(_cgroup())
    sweep = os.environ.get("SWEEP")
    revision = _read(Path(sweep) / "source-revision.txt") if sweep else ""
    return dict(
        platform=os.environ.get("STUDY_PLATFORM", "local"), host=platform.node(),
        nproc=os.cpu_count(), cores=n, affinity=n, affinity_cpus=cpus,
        slurm_cpus=slurm, allocated_cpus=int(requested) if requested and requested.isdigit() else None,
        shared_allocation=os.environ.get("STUDY_DEDICATED_CGROUP") == "0",
        cpu_quota=quota, memory_limit_bytes=memory, topology=_topology(cpus),
        provenance=dict(source_revision=revision or None, python=platform.python_version(),
                        kernel=platform.release(), machine=platform.machine(),
                        slurm_job_id=os.environ.get("SLURM_JOB_ID")),
        sample_period_s=SAMPLE_PERIOD)


def _live_children(pid):
    """Live descendants plus their reaped children, in clock ticks (Linux).

    Read the parent's counters before visiting its children to avoid double
    counting when a child exits and is reaped during the walk. A racing exit
    may defer accounting until the next poll.
    """
    ticks = 0
    # A child can be reaped between reading its parent's children file and
    # scanning the task directory. Its CPU time then moves to the parent.
    try:
        files = list((PROC / str(pid) / "task").glob("*/children"))
    except (FileNotFoundError, ProcessLookupError):
        return 0
    for children in files:
        for child in _read(children).split():
            # comm may itself contain spaces or parentheses. utime through
            # cstime are fields 14..17 after removing pid and comm.
            fields = _read(PROC / child / "stat").rpartition(")")[2].split()
            if len(fields) >= 15:
                ticks += sum(map(int, fields[11:15])) + _live_children(child)
    return ticks


class CPUClock:
    def __init__(self):
        self.group = _dedicated_group()
        self.hz = os.sysconf("SC_CLK_TCK") if (PROC / "self/task").exists() else None
        if self.group and self._usage() is not None:
            self.source = "slurm_cgroup_v2" if os.environ.get("SLURM_JOB_ID") else "cgroup_v2"
        else:
            self.group = None
            self.source = "rusage+proc" if self.hz else "rusage_reaped"

    def _usage(self):
        for line in _read(self.group / "cpu.stat").splitlines():
            if line.startswith("usage_usec "):
                return int(line.split()[1]) / 1e6
        return None

    def read(self):
        if self.group:
            usage = self._usage()
            if usage is None:
                raise RuntimeError("lost Slurm cgroup CPU counter")
            return usage
        own = resource.getrusage(resource.RUSAGE_SELF)
        children = resource.getrusage(resource.RUSAGE_CHILDREN)
        total = own.ru_utime + own.ru_stime + children.ru_utime + children.ru_stime
        if self.hz:
            total += _live_children(os.getpid()) / self.hz
        return total


class WorkerTimer:
    """Sample CPU consumption at 500 ms intervals plus the final partial one.

    The phase/step identify the end of an interval. A poll can straddle several
    commands. Use the tool events for exact per-command CPU and wall times.
    """
    def __init__(self, trace, run_id, rep, cores, phase):
        self.trace = str(trace) + ".samples"
        self.ids = dict(run_id=run_id, rep=rep, cores=cores)
        self.mark(phase, None)
        self.clock = CPUClock()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._poll, daemon=True)
        self.error = None
        self.summary = {}

    def mark(self, phase, step):
        self.active = (phase, step)

    def __enter__(self):
        self.start_cpu = self.last_cpu = self.clock.read()
        self.log = open(self.trace, "a", buffering=1)
        self.start = self.last = time.perf_counter()
        self.thread.start()
        return self

    def _poll(self):
        target = self.start + SAMPLE_PERIOD
        try:
            while not self.stop.wait(max(0, target - time.perf_counter())):
                self._sample()
                target = max(target + SAMPLE_PERIOD, self.last + SAMPLE_PERIOD / 2)
        except Exception as exc:
            self.error = exc

    def _sample(self):
        phase, step = self.active
        cpu = max(self.clock.read(), self.last_cpu)
        end = time.perf_counter()
        wall = end - self.last
        if wall <= 0:
            return
        seconds = cpu - self.last_cpu
        busy = seconds / wall
        entry = dict(type="cpu_sample", **self.ids, ts=time.time(), elapsed_s=end - self.start,
                     interval_s=wall, cpu_s=seconds, cpu_cores=busy,
                     cpu_pct=100 * busy / self.ids["cores"], phase=phase, step=step,
                     source=self.clock.source)
        self.log.write(json.dumps(entry) + "\n")
        self.last, self.last_cpu = end, cpu

    def __exit__(self, exc_type, exc, tb):
        self.stop.set()
        self.thread.join()
        try:
            if self.error:
                raise self.error
            self._sample()
            wall, cpu = self.last - self.start, self.last_cpu - self.start_cpu
            self.summary = dict(worker_wall=wall, worker_cpu=cpu,
                                worker_cpu_pct=100 * cpu / wall / self.ids["cores"],
                                worker_cpu_source=self.clock.source)
        finally:
            self.log.close()


def child_env():
    env = os.environ.copy()
    env.pop("OPENAI_API_KEY", None)
    env.pop("STUDY_KEY_FILE", None)
    env.pop("STUDY_PROXY_SOCKET", None)
    return env


def run_tool(cmd, repo, timeout):
    """Time one shell command and all children reaped by it."""
    prefix = shlex.split(os.environ.get("AGENT_SHELL_PREFIX", ""))
    env = child_env()
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter()
    with subprocess.Popen(prefix + ["bash", "-c", cmd], cwd=repo, env=env,
                          start_new_session=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
            rc = proc.returncode
            timed_out = rc == 124
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                stdout, stderr = proc.communicate(timeout=1)
            except subprocess.TimeoutExpired as exc:
                # An escaped descendant can keep the output pipes open.
                stdout, stderr = exc.stdout or b"", exc.stderr or b""
            rc = -9
            timed_out = True
            stderr += ("\n[TIMEOUT after %ss]" % timeout).encode()
    wall = time.perf_counter() - start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    user = after.ru_utime - before.ru_utime
    system = after.ru_stime - before.ru_stime
    # RUSAGE_CHILDREN reports a lifetime high-water mark, not an isolated peak.
    rss = after.ru_maxrss // 1024 if sys.platform == "darwin" else after.ru_maxrss
    fields = dict(rc=rc, wall=wall, cpu=user + system, cpu_user=user, cpu_system=system,
                  maxrss_kb=rss, timed_out=timed_out)
    return fields, (stdout + stderr).decode("utf-8", "replace")
