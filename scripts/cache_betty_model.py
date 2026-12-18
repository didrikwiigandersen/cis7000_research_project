#!/usr/bin/env python3
"""Stage and audit the pinned BF16 checkpoint. Run hashing on a compute worker."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

REPO = "Qwen/Qwen3-Coder-30B-A3B-Instruct"
REV = "b2cff646eb4bb1d68355c01b18ae02e7cf42d120"
SHARDS = {f"model-{i:05d}-of-00016.safetensors" for i in range(1, 17)}


def curl(url, destination, resume=False):
    flags = ["-C", "-"] if resume else []
    subprocess.run(["curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                    "--retry", "4", "--connect-timeout", "30", "--speed-time", "120",
                    "--speed-limit", "1024", *flags, "-o", str(destination), url], check=True)


def pinned_files(info):
    if info.get("id") != REPO or info.get("sha") != REV:
        raise ValueError("unexpected Hugging Face repository or revision")
    files = {entry["rfilename"]: entry for entry in info["siblings"]
             if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.(safetensors|json|jinja|txt)", entry["rfilename"])}
    required = {"config.json", "model.safetensors.index.json", "tokenizer.json", "tokenizer_config.json"}
    if not required <= files.keys() or {n for n in files if n.endswith(".safetensors")} != SHARDS:
        raise ValueError("expected all 16 shards, index, config and tokenizer")
    for name in SHARDS:
        if not re.fullmatch("[a-f0-9]{64}", files[name].get("lfs", {}).get("sha256", "")):
            raise ValueError(f"missing SHA-256 for {name}")
    return files


def audit(path, entry):
    size = entry["size"]
    if path.is_symlink() or path.stat().st_size != size:
        raise ValueError(f"unexpected file type or length for {path.name}")
    lfs = entry.get("lfs")
    algorithm = hashlib.sha256() if lfs else hashlib.sha1(f"blob {size}\0".encode())
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 << 20), b""):
            algorithm.update(chunk)
    digest = algorithm.hexdigest()
    if digest != (lfs["sha256"] if lfs else entry["blobId"]):
        raise ValueError(f"published digest mismatch for {path.name}")
    return {"bytes": size, "sha256" if lfs else "git_blob": digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="Fetch pinned metadata and absent files")
    args = parser.parse_args()
    os.umask(0o077)
    root = Path(os.environ.get("SWEEP", Path.home() / "sweep"))
    model = root / "hf" / REV
    model.mkdir(parents=True, exist_ok=True)
    (root / "logs").mkdir(exist_ok=True)
    manifest = root / "hf/model-manifest.json"
    if args.download:
        with tempfile.TemporaryDirectory(dir=model.parent) as tmp:
            incoming = Path(tmp) / "manifest.json"
            curl(f"https://huggingface.co/api/models/{REPO}/revision/{REV}?blobs=true", incoming)
            pinned_files(json.loads(incoming.read_text()))
            incoming.replace(manifest)
    files = pinned_files(json.loads(manifest.read_text()))

    def verify(name):
        path = model / name
        if args.download and not path.exists():
            temp = model / (name + ".part")
            if not temp.exists() or temp.stat().st_size != files[name]["size"]:
                curl(f"https://huggingface.co/{REPO}/resolve/{REV}/{name}", temp, resume=True)
            result = audit(temp, files[name])
            temp.replace(path)
        else:
            result = audit(path, files[name])
        print("verified", name, flush=True)
        return name, result

    with ThreadPoolExecutor(max_workers=2) as workers:
        receipt = dict(workers.map(verify, sorted(files)))
    cfg = json.loads((model / "config.json").read_text())
    weights = json.loads((model / "model.safetensors.index.json").read_text())
    if (set(weights["weight_map"].values()) != SHARDS or cfg["model_type"] != "qwen3_moe"
            or cfg.get("torch_dtype", cfg.get("dtype")) != "bfloat16"
            or cfg.get("quantization_config") is not None):
        raise ValueError("unexpected weights, model type or precision")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        meta = Path(tmp) / "model-verification.json"
        meta.write_text(json.dumps(dict(repository=REPO, revision=REV, dtype="bfloat16", files=receipt),
                                   indent=2) + "\n")
        meta.replace(root / meta.name)
        ready = Path(tmp) / "cache-model.log"
        ready.write_text("MODEL_READY " + REV + "\n")
        marker = root / "logs" / ready.name
        if not marker.exists() or ready.read_text().strip() not in marker.read_text().splitlines():
            ready.replace(marker)
    print("MODEL_READY", REV)


if __name__ == "__main__":
    main()
