"""Launch the pinned BF16 model with a per-job token. Never put the token on the CLI."""
import os
from pathlib import Path
import re
import runpy
import shutil
import signal
import stat
import subprocess
import sys
import tempfile


def betty_archive():
    """Restrict local staging to the GPU partitions used by queue_study.sh."""
    if (os.environ.get("STUDY_PLATFORM") == "betty" and os.environ.get("SLURM_JOB_ID")
            and os.environ.get("SLURM_JOB_PARTITION") in ("b200-mig90", "dgx-b200")):
        path = Path(os.environ["SWEEP"]) / "cache/sglang-site.tar"
        if path.exists():
            return path
    return None


def local_scratch(size):
    # The tar is uncompressed. Allow for filesystem blocks, metadata and
    # runtime scratch beyond the extracted payload.
    needed = size + max(size // 10, 1 << 30)
    for directory in (os.environ.get("SLURM_TMPDIR"), "/tmp"):
        if not directory or not os.access(directory, os.W_OK | os.X_OK):
            continue
        if shutil.disk_usage(directory).free >= needed:
            return directory
    raise SystemExit(f"Need {needed / 2**30:.1f} GiB free in SLURM_TMPDIR or /tmp for SGLang")


def configure_betty_compat(env):
    """Optionally select the private CUDA 13.1 libraries for this child only."""
    compat = Path(env["SWEEP"]) / "cache/cuda-compat-13-1/usr/local/cuda-13.1/compat"
    try:
        library = (compat / "libcuda.so.1").stat()  # Follow the package's version symlink.
        if (not stat.S_ISREG(library.st_mode) or library.st_uid != os.geteuid()
                or library.st_mode & 0o022 or compat.stat().st_mode & 0o022):
            return
        versions = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
            text=True, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return
    drivers = {line.strip() for line in versions.splitlines() if line.strip()}
    if len(drivers) != 1 or not re.fullmatch(r"(570|580)(?:\.\d+)*", drivers.pop()):
        return
    previous = env.get("LD_LIBRARY_PATH")
    env["LD_LIBRARY_PATH"] = str(compat) + (os.pathsep + previous if previous else "")
    print("Using private CUDA 13.1 compatibility libraries for SGLang", flush=True)


def run_staged(site):
    """Supervise the whole GPU service so its import path lives until shutdown."""
    python = getattr(sys, "_base_executable", None) or sys.executable
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    env.pop("PYTHONHOME", None)
    env.update(PYTHONPATH=str(site), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
               PATH=str(Path(python).parent) + os.pathsep + env.get("PATH", ""))
    # Ninja is a wheel script, stored outside the archived site-packages tree.
    tools = Path(env["SWEEP"]) / "envs/sglang/bin"
    if (tools / "ninja").is_file():
        env["PATH"] = env["PATH"] + os.pathsep + str(tools)
    configure_betty_compat(env)
    # Start a fresh interpreter outside the (possibly incomplete) VAST venv.
    # Spawned children inherit PYTHONPATH. No key appears in the process argv.
    proc = subprocess.Popen([python, "-s", "-u", str(Path(__file__).resolve()), "--staged"],
                            env=env, start_new_session=True)
    try:
        return proc.wait()
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()


def stage_and_serve(path):
    if sys.version_info[:2] != (3, 10):
        raise SystemExit("Betty SGLang archive requires Python 3.10")

    def terminate(signum, frame):
        # study.sbatch stops this supervisor with SIGTERM on completion.
        raise SystemExit(128 + signum)

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        # Hold the published inode across the space check and extraction, even
        # if the packer atomically replaces the archive during this job.
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as archive:
            info = os.fstat(archive.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077):
                raise SystemExit("Expected a private, user-owned regular file for the SGLang archive")
            scratch = local_scratch(info.st_size)
            with tempfile.TemporaryDirectory(prefix="sglang-site-", dir=scratch) as directory:
                site = Path(directory).resolve()
                print(f"Staging SGLang at {site}", flush=True)
                env = os.environ.copy()
                env.pop("TAR_OPTIONS", None)
                subprocess.run(["tar", "-xf", "-", "-C", str(site)], stdin=archive, env=env, check=True)
                if not (site / "sglang/launch_server.py").is_file():
                    raise SystemExit("SGLang archive is missing sglang/launch_server.py")
                return run_staged(site)
    finally:
        signal.signal(signal.SIGTERM, previous)


def launch():
    model = Path(os.environ["MODEL_PATH"])
    if model.name != 'b2cff646eb4bb1d68355c01b18ae02e7cf42d120':
        sys.exit('unexpected model revision')
    if len(list(model.glob('model-*-of-00016.safetensors'))) != 16:
        sys.exit('model cache is incomplete')
    key = Path(os.environ['STUDY_KEY_FILE']).read_text().strip()
    if len(key) < 32:
        sys.exit('missing job credential')
    sys.argv = ['sglang.launch_server', '--model-path', str(model),
                '--served-model-name', 'Qwen/Qwen3-Coder-30B-A3B-Instruct',
                '--host', os.environ['BIND_HOST'], '--port', os.environ['PORT'],
                '--dtype', 'bfloat16', '--context-length', '98304',
                '--max-running-requests', '2', '--chunked-prefill-size', '4096',
                '--api-key', key]
    runpy.run_module('sglang.launch_server',run_name='__main__')


if __name__ == '__main__':
    staged = sys.argv[1:] == ["--staged"]
    archive = None if staged else betty_archive()
    if archive is not None:
        sys.exit(stage_and_serve(archive))
    if staged:
        # PYTHONPATH alone skips .pth files such as the CUTLASS DSL import path.
        import site
        before = set(sys.path)
        directory = os.environ["PYTHONPATH"]
        site.addsitedir(directory)
        os.environ["PYTHONPATH"] = os.pathsep.join([directory] + [p for p in sys.path if p not in before])
    launch()
