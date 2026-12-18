#!/usr/bin/env python3
"""Build an offline, relocatable SGLang site-packages archive on a Betty CPU worker.

Run "$SWEEP/envs/tools/bin/python" -B scripts/pack_sglang.py in a compute job.
Extract the tar directly into an empty local directory on the GPU worker and
put that directory on PYTHONPATH for the same Python 3.10 ABI.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from email.parser import BytesHeaderParser
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile


def wheel_names(path):
    """Recover PEP 427 wheel names. HTTP-v2 also caches HTML, metadata and sdists."""
    with open(path, "rb") as stream:
        if stream.read(4) != b"PK\x03\x04":
            return []
        with zipfile.ZipFile(stream) as wheel:
            roots = [n for n in wheel.namelist() if re.fullmatch(r"[^/]+\.dist-info/WHEEL", n)]
            if not roots:
                return []
            if len(roots) != 1:
                raise ValueError("multiple wheel metadata roots")
            meta = roots[0][:-5] + "METADATA"
            parser = BytesHeaderParser()
            metadata = parser.parsebytes(wheel.read(meta))
            info = parser.parsebytes(wheel.read(roots[0]))
    name = re.sub(r"[-_.]+", "_", metadata["Name"] or "").lower()
    version = metadata["Version"] or ""
    build = info.get("Build", "")
    if (not re.fullmatch(r"[a-z0-9_]+", name)
            or not re.fullmatch(r"[A-Za-z0-9_+!.]+", version)
            or (build and not re.fullmatch(r"[0-9][A-Za-z0-9_.]*", build))):
        raise ValueError("invalid wheel name, version or build")
    prefix = f"{name}-{version}" + (f"-{build}" if build else "")
    tags = set(info.get_all("Tag", []))
    if not tags or any(not re.fullmatch(r"[A-Za-z0-9_.]+(-[A-Za-z0-9_.]+){2}", t) for t in tags):
        raise ValueError("missing or malformed WHEEL tag")
    # Collapse equivalent tags, e.g. py2.py3-none-any. Never invent unsupported
    # Python/ABI combinations when the wheel lists independent pairs.
    axes = [sorted(set(axis)) for axis in zip(*(tag.split("-") for tag in tags))]
    if len(axes[0]) * len(axes[1]) * len(axes[2]) == len(tags):
        tags = {"-".join(".".join(axis) for axis in axes)}
    return [f"{prefix}-{tag}.whl" for tag in sorted(tags)]


def scan_branch(branch):
    found = []
    for directory, _, files in os.walk(branch):
        for filename in files:
            if not filename.endswith((".body", ".whl")):
                continue
            path = Path(directory) / filename
            try:
                for name in wheel_names(path):
                    found.append((name, path))
            except (OSError, KeyError, ValueError, zipfile.BadZipFile, RuntimeError) as exc:
                print(f"Skipping unreadable cache entry {path}: {exc}", file=sys.stderr)
    return found


def inventory(cache):
    # Pip shards the HTTP cache by hash. Walk independent first-level shards
    # concurrently to keep remote metadata round trips off the critical path.
    branches = []
    for tree in [cache / "http-v2", cache / "wheels"]:
        if tree.is_dir():
            entries = sorted(tree.iterdir())
            if any(p.is_file() for p in entries):
                branches.append(tree)
            else:
                branches.extend(entries)
    wheels = {}
    with ThreadPoolExecutor(max_workers=12) as pool:
        for found in pool.map(scan_branch, branches):
            for name, path in found:
                if name not in wheels or path.stat().st_mtime > wheels[name].stat().st_mtime:
                    wheels[name] = path
    if not wheels:
        raise SystemExit(f"No readable cached wheels in {cache}/http-v2 or {cache}/wheels")
    return wheels


def stage(wheels, wheelhouse):
    wheelhouse.mkdir()
    copies = {}
    for i, (name, source) in enumerate(sorted(wheels.items()), 1):
        target = wheelhouse / name
        if source in copies:
            os.link(copies[source], target)
        else:
            # Copy compressed bytes once from VAST. Do not copy file attributes.
            shutil.copyfile(source, target)
            copies[source] = target
        if i % 50 == 0 or i == len(wheels):
            print(f"Staged {i}/{len(wheels)} wheels on scratch", flush=True)


def install(work, requirement):
    wheelhouse = work / "wheels"
    envdir = work / "venv"
    venv.EnvBuilder(with_pip=False, symlinks=True).create(envdir)
    python = envdir / "bin/python"
    # Use the invoking tools interpreter's pip, targeting only the empty
    # scratch environment. This also isolates pip check from unrelated tools.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PIP_")
           and k not in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV")}
    env.update(PIP_CONFIG_FILE=os.devnull, PYTHONDONTWRITEBYTECODE="1",
               PYTHONNOUSERSITE="1", TMPDIR=str(work))
    pip = [sys.executable, "-B", "-I", "-m", "pip", "--python", str(python),
           "--disable-pip-version-check", "--no-input", "--no-cache-dir"]
    cmd = pip + ["install", "--no-index", "--find-links", str(wheelhouse),
                 "--only-binary=:all:", "--no-compile", "--retries", "0", requirement]
    print(f"Offline installation of {requirement} using {sys.executable}", flush=True)
    if subprocess.run(cmd, cwd=work, env=env).returncode:
        raise SystemExit("Offline pip install failed. See pip's missing requirement or conflict above. "
                         "Check for a matching CPython 3.10 Linux wheel in the cache and pip >=22.3 "
                         "in the tools environment. No archive was published.")
    if subprocess.run(pip + ["check"], cwd=work, env=env).returncode:
        raise SystemExit("pip check failed in the scratch environment. No archive was published.")
    # Resolve platform-dependent lib/lib64 layouts with the target interpreter.
    paths = subprocess.check_output(
        [str(python), "-I", "-B", "-c",
         "import sysconfig; print(sysconfig.get_path('purelib')); print(sysconfig.get_path('platlib'))"],
        cwd=work, env=env, text=True).splitlines()
    sites = {Path(p).resolve() for p in paths}
    if len(sites) != 1 or not all(envdir.resolve() in p.parents and p.is_dir() for p in sites):
        raise SystemExit(f"Unexpected scratch site-packages layout: {paths}")
    return sites.pop()


def publish(site, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=output.parent, prefix=output.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb", buffering=4 << 20) as stream:
            with tarfile.open(fileobj=stream, mode="w", copybufsize=1 << 20) as tar:
                for path in sorted(site.iterdir()):
                    tar.add(path, arcname=path.name)
        os.replace(name, output)
    finally:
        Path(name).unlink(missing_ok=True)
    print(f"Published {output} ({output.stat().st_size / 2**30:.2f} GiB)", flush=True)


def main():
    sweep = Path(os.environ.get("SWEEP", Path.home() / "sweep")).expanduser()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cache-dir", type=Path, default=sweep / "cache/pip")
    ap.add_argument("--output", type=Path, default=sweep / "cache/sglang-site.tar")
    ap.add_argument("--scratch", type=Path, default=Path(os.environ.get("TMPDIR") or "/tmp"))
    ap.add_argument("--requirement", default="sglang[all]==0.5.21")
    ap.add_argument("--scan-only", action="store_true", help="list reconstructed wheel names and exit")
    args = ap.parse_args()
    if not re.fullmatch(r"sglang(?:\[all\])?==[A-Za-z0-9+!.]+", args.requirement):
        ap.error("--requirement must be an exact offline sglang or sglang[all] version pin")
    if not args.scan_only and sys.version_info[:2] != (3, 10):
        ap.error("use the Python 3.10 interpreter at $SWEEP/envs/tools/bin/python")
    print(f"Scanning {args.cache_dir}", flush=True)
    wheels = inventory(args.cache_dir)
    print(f"Found {len(wheels)} cached wheel names", flush=True)
    if args.scan_only:
        print("\n".join(sorted(wheels)))
        return
    version = args.requirement.split("==")[1]
    if not any(name.startswith(f"sglang-{version}-") for name in wheels):
        raise SystemExit(f"No cached wheel for {args.requirement} in {args.cache_dir}. "
                         "Check --cache-dir and --scan-only.")
    with tempfile.TemporaryDirectory(prefix="sglang-pack-", dir=args.scratch.resolve()) as temp:
        work = Path(temp)
        print(f"Scratch {work}: {shutil.disk_usage(work).free / 2**30:.1f} GiB free", flush=True)
        stage(wheels, work / "wheels")
        site = install(work, args.requirement)
        print("Writing uncompressed site-packages archive", flush=True)
        publish(site, args.output)


if __name__ == "__main__":
    try:
        main()
    except OSError as exc:
        sys.exit(f"SGLang packaging failed: {exc}")
