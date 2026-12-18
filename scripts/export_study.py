#!/usr/bin/env python3
"""Take a new, private, hash-verified snapshot of a worker's ~/sweep via SSH.

Use --study-id ID to select a single campaign at ~/sweep/studies/ID.
Add --restored to select its sensitivity study at ~/sweep/studies/restored/ID.
The destination must be new or empty. No remote writes or synchronization of
deletions. Use --repos only for trusted workload archives. Generated source,
traces and job output can contain sensitive research data.
"""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile


def allowed(name, repos):
    """Explicit export set. Used on both ends of the connection."""
    if any(ord(c) < 32 or ord(c) == 127 for c in name) or "\\" in name:
        return False
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    if name in {"source-revision.txt", "study_hardware.txt", "source-sha256.txt", "model-verification.json",
                "source-sha256-live.txt", "source-sha256-before-sampler-fix.txt",
                "sglang-packages.txt", "script-checksums.txt",
                "experiment.json", "prompt.txt", "protocol-sha256.txt", "restoration.json"}:
        return True
    task = r"c[1-4]_t0[1-5]"
    run = task + r"__rec_c[0-9]+_r[0-9]+(?:_j[0-9]+)?"
    replay = run + r"__c[0-9]+(?:_j[0-9]+)?\.jsonl"
    if parts[0] == "logs":
        if len(parts) == 3 and re.fullmatch(r"validation_[A-Za-z0-9_-]+", parts[1]):
            return (parts[2] in {"checks.txt", "validated", "toolchain.txt"} or
                    bool(re.fullmatch(r"[A-Za-z0-9_.-]+\.log", parts[2]) and not
                         re.search(r"secret|key|token|server|credential|model|\.tmp", parts[2], re.I)))
        return len(parts) == 2 and bool(
            parts[1] in {"submitted.txt", "submissions.log", "validation.id", "control.log"} or
            re.fullmatch(r"study_control_[0-9]+\.out", parts[1]) or
            re.fullmatch(r"array_[0-9]+\.cells", parts[1]) or
            re.fullmatch(r"(?:sweep_(?:validate|cputest|isolation|modelcheck|toolchain)|study_(?:pilot|record)(?:_cpu)?"
                         r"|study_replay_[0-9]+)_[0-9]+(?:_[0-9]+)?\.out", parts[1]) or
            re.fullmatch(replay + r"\.log", parts[1]) or
            re.fullmatch(r"(?:rec_" + task + r"_r\d+|rep_" + run + r"_c\d+)_\d+\.out", parts[1]))
    if parts[0] == "replays":
        return len(parts) == 2 and bool(re.fullmatch(replay + r"(?:\.(?:samples|audit))?", parts[1]))
    if len(parts) < 3 or parts[0] != "runs" or not re.fullmatch(run, parts[1]):
        return False
    if len(parts) == 3:
        return parts[2] in {"trace.jsonl", "trace.jsonl.samples", "check.txt", "check.log", "grade.json"}
    if not repos or parts[2] != "repo":
        return False
    if parts[3] == ".git":
        # Never import repository hooks, local remotes, alternates or host config.
        git = "/".join(parts[4:])
        return bool(re.fullmatch(r"HEAD|index|packed-refs|refs/heads/[A-Za-z0-9_./-]+|"
                                 r"objects/[0-9a-f]{2}/[0-9a-f]{38,62}|"
                                 r"objects/pack/pack-[0-9a-f]+\.(pack|idx|rev)", git))
    forbidden = {"node_modules", "build", "dist", "target", "__pycache__", "venv", ".venv",
                 ".cache", "cache", "envs", "hf", "tmp", ".ssh", ".aws", ".git", ".gnupg",
                 ".npmrc", ".netrc", ".pypirc", ".git-credentials", "id_rsa", "id_ed25519"}
    return not any(part in forbidden or part.startswith((".env", ".#")) or
                   re.search(r"credential|secret|^token$|\.(pem|key|p12|tmp|swp|pyc)$|~$", part, re.I)
                   for part in parts[3:])


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def inventory(root, repos):
    """List regular files without following links. Hash immutable raw inputs."""
    files = {}
    for folder, dirs, names in os.walk(root, onerror=lambda exc: sys.exit(str(exc))):
        base = Path(folder)
        if base == root:
            dirs[:] = sorted({"runs", "replays", "logs"}.intersection(dirs))
        elif base == root / "logs":
            dirs[:] = [d for d in dirs if d.startswith("validation_")]
        elif base == root / "replays" or base.parent == root / "logs":
            dirs[:] = []
        elif base == root / "runs":
            dirs[:] = [d for d in dirs if allowed("runs/" + d + "/trace.jsonl", repos)]
        elif base.parent == root / "runs":
            dirs[:] = ["repo"] if repos and "repo" in dirs else []
        else:
            dirs[:] = [d for d in dirs if d not in {"build", "dist", "target", "node_modules",
                                                    ".aws", ".ssh", "envs", "hf", "cache", ".cache"}]
        for filename in names:
            path = base / filename
            name = path.relative_to(root).as_posix()
            if allowed(name, repos) and not path.is_symlink() and path.is_file():
                # Job logs can grow during a snapshot. Hash the delivered version locally.
                files[name] = None if name.startswith("logs/") and not name.endswith("/checks.txt") else digest(path)
    return files


def study_path(study_id, restored=False):
    if study_id is None:
        if restored:
            raise ValueError("--restored requires --study-id")
        return "sweep"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", study_id):
        raise ValueError("Invalid --study-id. Use 1–64 letters, digits, underscores or hyphens starting with a letter or digit.")
    return f"sweep/studies/restored/{study_id}" if restored else f"sweep/studies/{study_id}"


def remote_files(ssh, repos, study_id=None, restored=False):
    source = study_path(study_id, restored)
    script = ("import hashlib,json,os,re,sys\nfrom pathlib import Path\n" +
              "\n".join(inspect.getsource(fn) for fn in (allowed, digest, inventory)) +
              f"\nroot = Path.home() / {source!r}\n"
              "base = Path.home() / 'sweep'\n"
              "for part in root.relative_to(base).parts:\n"
              "    base = base / part\n"
              "    if base.is_symlink():\n"
              "        sys.exit('Unexpected link in study path')\n"
              f"print(json.dumps(inventory(root, {repos})))\n")
    result = subprocess.run(ssh + ["python3 -"], input=script, stdout=subprocess.PIPE,
                            text=True, check=True)
    files = json.loads(result.stdout)
    if not files or not isinstance(files, dict):
        raise ValueError(f"No selected study files under ~/{source}")
    for name, sha in files.items():
        if not allowed(name, repos) or (not name.startswith("logs/") and
                                        not re.fullmatch("[0-9a-f]{64}", sha or "")):
            raise ValueError("Unexpected path or missing digest in remote inventory")
    return files


def verify(root, files):
    found = set()
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("Unexpected link or special file")
        if path.is_dir():
            path.chmod(0o700)
            continue
        if name not in files:
            raise ValueError("Unlisted file in transfer")
        path.chmod(0o700 if "/repo/" in name and path.stat().st_mode & 0o100 else 0o600)
        found.add(name)
        sha = digest(path)
        if files[name] is not None and sha != files[name]:
            raise ValueError(f"SHA-256 mismatch for {name}. Retry from a stable source.")
        files[name] = sha
    if found != files.keys():
        raise ValueError(f"{len(files) - len(found)} files missing from the export")


def job_ids(root, names):
    ids = set()
    for name in names:
        path = root / name
        if name == "logs/submitted.txt":
            for line in path.read_text().splitlines():
                fields = line.split()
                if len(fields) == 3 and fields[1] in {"pilot", "record", "pilot-replay", "priority-replay", "replay", "control"}:
                    ids.add(fields[2])
        elif name.endswith(".jsonl"):
            with path.open("rb") as f:
                for line in f:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and event.get("type") in {"meta", "replay_meta"}:
                        provenance = event.get("provenance") or {}
                        if isinstance(provenance, dict):
                            ids.add(str(provenance.get("slurm_job_id")))
                        ids.add(str(event.get("slurm_job_id")))
        elif name.startswith("logs/"):
            match = re.fullmatch(r"logs/(?:sweep_(?:validate|cputest|isolation|modelcheck|toolchain)|study_"
                                 r"(?:pilot|record)(?:_cpu)?|study_control|study_replay_\d+)_(\d+)(?:_\d+)?\.out", name)
            if match:
                ids.add(match[1])
    return sorted((s for s in ids if re.fullmatch("[1-9][0-9]{0,11}", s)), key=int)


def cpu_seconds(value):
    """Slurm uses [days-]hours:minutes:seconds or minutes:seconds with fractions."""
    if not re.fullmatch(r"(?:\d+-)?(?:\d+:)?\d+:\d+(?:\.\d+)?", value):
        return None
    days, _, rest = value.rpartition("-")
    seconds = 0.0
    for part in rest.split(":"):
        seconds = seconds * 60 + float(part)
    return int(days or 0) * 86400 + seconds


FIELDS = "JobID,JobIDRaw,JobName,ElapsedRaw,AllocCPUS,TotalCPU,CPUTimeRAW,State,MaxRSS".split(",")


def accounting(root, ssh, ids):
    # Request the current user's enumerated study jobs only. Never query the whole account.
    jobs = {}
    for start in range(0, len(ids), 100):
        subset = ids[start:start+100]
        cmd = ("export SLURM_CONF=/cm/shared/apps/slurm/etc/slurm/slurm.conf; "
               '/cm/local/apps/slurm/current/bin/sacct -n -P --array -u "$(id -un)" -j ' +
               ",".join(subset) + " --format=" + ",".join(FIELDS))
        lines = subprocess.run(ssh + [cmd], check=True, text=True, stdout=subprocess.PIPE).stdout
        for line in lines.splitlines():
            if not line.strip():
                continue
            values = line.split("|")
            if len(values) != len(FIELDS):
                raise ValueError("Unexpected sacct output")
            row = dict(zip(FIELDS, values))
            key = row["JobID"]
            if re.fullmatch(r"\d+(?:_\d+)?(?:\.(?:batch|extern|\d+))?", key):
                jobs[key] = row
    arrays = {job.split("_")[0] for job in jobs if "_" in job}
    output = root / "slurm_accounting.csv"
    with output.open("w", newline="") as f:
        fields = FIELDS + ["TotalCPUSeconds", "CPUUtilPct", "CountInTotals"]
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for key, row in sorted(jobs.items()):
            # Allocation rows already include steps. Array children supersede an umbrella row.
            row["CountInTotals"] = int("." not in key and key not in arrays)
            used = cpu_seconds(row["TotalCPU"])
            reserved = int(row["CPUTimeRAW"]) if row["CPUTimeRAW"].isdigit() else 0
            row["TotalCPUSeconds"] = used
            if reserved and used is not None:
                row["CPUUtilPct"] = round(100 * used / reserved, 5)
            writer.writerow(row)
    known = {row[field].split("_")[0].split(".")[0]
             for row in jobs.values() for field in ("JobID", "JobIDRaw")}
    return {"requested_job_ids": ids, "rows": len(jobs),
            "missing_job_ids": sorted(set(ids) - known)}


def export(args):
    target = args.output
    if not target.is_absolute() or target.is_symlink() or (target.exists() and any(target.iterdir())):
        raise ValueError("Choose a new or empty absolute output directory. Exports never merge.")
    if not re.fullmatch(r"(?:[A-Za-z0-9_][\w.-]*@)?[A-Za-z0-9][A-Za-z0-9_.-]*", args.host):
        raise ValueError("Expected an SSH alias or user@hostname")
    if args.accounting and args.platform != "betty":
        raise ValueError("--accounting is available only for Betty")
    study_id = getattr(args, "study_id", None)
    restored = getattr(args, "restored", False)
    source = study_path(study_id, restored)
    ssh = ["ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oForwardAgent=no",
           "-oClearAllForwardings=yes", "-oConnectTimeout=30"]
    if args.socket:
        ssh.extend(["-S", str(args.socket.expanduser())])
    if args.identity:
        ssh.extend(["-oIdentitiesOnly=yes", "-i", str(args.identity.expanduser())])
    if args.known_hosts:
        ssh.extend(["-o", "UserKnownHostsFile=" + str(args.known_hosts.expanduser())])
    remote = ssh + [args.host]
    files = remote_files(remote, args.repos, study_id, restored)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".export-") as directory:
        root = Path(directory)
        # Relative home paths and individual filenames work with OpenBSD openrsync
        # as well as GNU/Linux rsync. No glob expansion or remote file list.
        subprocess.run(["rsync", "-Rt", "--files-from=-", "-e", shlex.join(ssh),
                        f"{args.host}:{source}/", str(root) + "/"],
                       input="".join(name + "\n" for name in sorted(files)), text=True, check=True)
        verify(root, files)
        metadata = dict(platform=args.platform, captured_utc=datetime.now(timezone.utc).isoformat(),
                        repos=args.repos, remote_file_count=len(files))
        if study_id is not None:
            metadata["study_id"] = study_id
        if restored:
            metadata["restored"] = True
        if args.accounting:
            metadata["accounting"] = accounting(root, remote, job_ids(root, files))
            files["slurm_accounting.csv"] = digest(root / "slurm_accounting.csv")
        (root / "export.json").write_text(json.dumps(metadata, indent=2) + "\n")
        files["export.json"] = digest(root / "export.json")
        (root / "SHA256SUMS").write_text("".join(f"{sha}  {name}\n" for name, sha in sorted(files.items())))
        root.rename(target)
    print(f"Verified {metadata['remote_file_count']} study files in {target}")
    if args.accounting:
        info = metadata["accounting"]
        print(f"Slurm rows {info['rows']}, requested IDs {len(info['requested_job_ids'])}, "
              f"unmatched IDs {len(info['missing_job_ids'])}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--platform", choices=["betty", "aws"], required=True)
    parser.add_argument("--study-id", help="Export only ~/sweep/studies/ID, leaving the default ~/sweep snapshot separate")
    parser.add_argument("--restored", action="store_true", help="Select ~/sweep/studies/restored/ID with --study-id")
    parser.add_argument("--socket", type=Path, help="OpenSSH ControlPath")
    parser.add_argument("--identity", type=Path, help="SSH private key, used locally only")
    parser.add_argument("--known-hosts", type=Path, help="Local pinned SSH host keys")
    parser.add_argument("--repos", action="store_true", help="Include source and Git history, omit symlinks and build caches")
    parser.add_argument("--accounting", action="store_true", help="Collect Betty sacct rows for study jobs only")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        export(args)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        if isinstance(exc, subprocess.CalledProcessError):
            parser.exit(1, f"Export failed. {exc.cmd[0]} exited with status {exc.returncode}.\n")
        parser.exit(1, f"Export failed. {exc}\n")


if __name__ == "__main__":
    main()
