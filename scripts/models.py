"""Fetch pinned Hugging Face checkpoints or launch one local vLLM service."""

import argparse, json, os, subprocess, sys, time, signal
from pathlib import Path
from urllib.request import urlopen

root = Path(__file__).resolve().parents[1]
registry = json.loads((root / "configs/models/registry.json").read_text())
p = argparse.ArgumentParser(description=__doc__)
p.add_argument("action", choices=["download", "serve"])
p.add_argument("--model", choices=registry)
p.add_argument("--all", action="store_true")
p.add_argument("--gpus", default="0")
p.add_argument("--path", type=Path)
p.add_argument("--port", type=int, default=8000)
p.add_argument("--max-model-len", type=int, default=16384)
p.add_argument("--memory", type=float, default=0.88)
p.add_argument("--tools", choices=["native", "text", "none"], default="text")
a = p.parse_args()
folder = Path(os.getenv("MODELS_DIR", root / "models")).expanduser()
if a.action == "download":
    from huggingface_hub import snapshot_download

    if not (a.model or a.all):
        p.error("Specify --model or --all")
    for alias in registry if a.all else [a.model]:
        record = registry[alias]
        dest = folder / alias
        snapshot_download(
            repo_id=record["repo"],
            revision=record["revision"],
            local_dir=dest,
            ignore_patterns=[
                "original/*",
                "*.bin",
                "*.pth",
                "*.gguf",
                "*.h5",
                "*.msgpack",
            ],
        )
        (dest / "schemaflex-manifest.json").write_text(json.dumps(record, indent=2))
    sys.exit()
if not a.model or a.all:
    p.error("Serve one --model at a time")
path = a.path or folder / a.model
if not (path / "config.json").is_file():
    p.error(f"No config.json in {path}. Download the model or use --path.")
if a.model == "llama-3.1-8b":
    p.error("The base model has no chat template. Use the Instruct model for dialogue.")
port = a.port if a.tools != "text" else a.port + 10000
cmd = [
    str(Path(sys.executable).parent / "vllm"),
    "serve",
    str(path),
    "--served-model-name",
    a.model,
    "--host",
    "127.0.0.1",
    "--port",
    str(port),
    "--tensor-parallel-size",
    str(len(a.gpus.split(","))),
    "--max-model-len",
    str(a.max_model_len),
    "--gpu-memory-utilization",
    str(a.memory),
    "--dtype",
    "bfloat16",
]
if a.tools == "native":
    if a.model.startswith("gemma"):
        p.error("Use --tools text for Gemma 3")
    cmd += [
        "--enable-auto-tool-choice",
        "--tool-call-parser",
        "hermes" if a.model.startswith("qwen") else "llama3_json",
    ]
os.environ["CUDA_VISIBLE_DEVICES"] = a.gpus
if a.tools != "text":
    os.execv(cmd[0], cmd)
children = []


def shutdown(*args):
    raise SystemExit(130)


signal.signal(signal.SIGTERM, shutdown)
try:
    backend = subprocess.Popen(cmd, start_new_session=True)
    children.append(backend)
    for _ in range(900):
        if backend.poll() is not None:
            sys.exit("vLLM failed during startup")
        try:
            with urlopen(f"http://127.0.0.1:{port}/health", timeout=2):
                break
        except OSError:
            time.sleep(1)
    else:
        sys.exit("vLLM startup timed out")
    children.append(
        subprocess.Popen(
            [
                sys.executable,
                str(root / "scripts/text_tools.py"),
                "--port",
                str(a.port),
                "--backend",
                f"http://127.0.0.1:{port}",
            ],
            start_new_session=True,
        )
    )
    while all(c.poll() is None for c in children):
        time.sleep(1)
    sys.exit("A serving process stopped")
finally:
    for child in children:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
    for child in children:
        try:
            child.wait(timeout=20)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
