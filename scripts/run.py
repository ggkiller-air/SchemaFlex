"""One task at a time, resumable across machines with a shared run directory."""

import argparse
import collections
import csv
import fcntl
import hashlib
import json
import os
import random
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
METHODS = {
    "tau2": ["schemaflex", "react", "hiagent", "direct", "lightwm-ablation", "eca"],
    "toolsandbox": ["schemaflex", "react", "hiagent", "lightwm-ablation"],
    "sopbench": ["schemaflex", "react", "hiagent"],
    "alfworld": ["react", "lightwm", "compiled"],
}


def read(path):
    return json.loads((ROOT / path).read_text())


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def write(p, data):
    tmp = p.with_suffix(".tmp." + str(os.getpid()))
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n")
    tmp.replace(p)


def tasks(a):
    b = a.benchmark
    if b == "toolsandbox":
        if a.suite == "paper":
            paper = read("configs/tasksets/paper54_scenarios.json")
            groups = {"all": paper["single_user"] + paper["multi_user_turn"]}
        else:
            groups = {"all": read(f"configs/tasksets/toolsandbox-{a.suite}.json")}
    elif b == "alfworld":
        groups = {
            "valid_unseen": read(
                "configs/tasksets/alfworld-"
                + ("paper50" if a.suite == "paper" else "valid-unseen")
                + ".json"
            )
        }
    elif a.suite == "strat90":
        groups = {"telecom": read("configs/tasksets/telecom-strat90.json")}
    else:
        groups = read("configs/tasksets/" + b + "-full.json")
        if b == "sopbench" and a.suite == "paper":
            groups = {k: groups[k] for k in ("hotel", "library")}
    if a.split:
        path = ROOT / "configs/tasksets/schema-research-v1" / (a.split + ".csv")
        with path.open(newline="") as f:
            members = {
                (row["domain"], row["task_id"])
                for row in csv.DictReader(f)
                if row["benchmark"] == b
            }
        if not members or not members.issubset((d, k) for d, ids in groups.items() for k in ids):
            raise SystemExit(f"Research split does not match the benchmark task list: {path}")
        groups = {d: [k for k in ids if (d, k) in members] for d, ids in groups.items()}
    if a.domain != "all":
        if a.domain not in groups:
            raise SystemExit("Domain not in suite: " + a.domain)
        groups = {a.domain: groups[a.domain]}
    ids = [
        (d, k)
        for d, group in groups.items()
        for k in group
        if not a.task_id or k == a.task_id
    ]
    if not ids or len(set(ids)) != len(ids):
        raise SystemExit("Empty or duplicate task IDs")
    return ids[: a.limit]


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def verify(b):
    pin = read("configs/benchmarks.json")[b]
    repo = ROOT / "benchmark" / b
    if git("-C", str(repo), "rev-parse", "HEAD") != pin["commit"] or git(
        "-C", str(repo), "status", "--porcelain", "--untracked-files=normal"
    ):
        raise SystemExit(f"Unexpected benchmark revision or dirty checkout: {b}")
    return pin["commit"]


def prepare(a, d):
    if a.benchmark == "tau2":
        folder = "telecom_compiled" if d == "telecom" else d + "_compiled"
        if a.scheduler:
            os.environ.update({"SCHEMAFLEX_" + k: v for k, v in read("configs/telecom-corrected.json").items()})
            os.environ["SCHEMAFLEX_SCHEDULER_POLICY"] = "base" if a.scheduler == "schema_order" else a.scheduler
        os.environ["SCHEMAFLEX_SPEC_DIR"] = str(a.schema_root / folder)
    if a.benchmark == "sopbench":
        os.environ["SCHEMAFLEX_SOP_SPEC_DIR"] = str(a.schema_root / "sopbench_compiled")
    if a.benchmark == "toolsandbox":
        os.environ["SCHEMAFLEX_TS_SPEC_DIR"] = str(a.schema_root / "toolsandbox_compiled")


class Remote:
    def __init__(self, a, *, customer=False):
        from openai import OpenAI

        self.a = a
        self.model = a.user_model if customer else a.model
        self.customer = customer
        self.client = OpenAI(
            base_url=a.user_url if customer else a.base_url,
            api_key=os.environ["USER_API_KEY"] if customer else os.getenv("SLM_API_KEY", "EMPTY"),
            timeout=a.user_timeout if customer else a.timeout,
            max_retries=1,
        )
        self.usage = collections.Counter()

    def complete(self, messages):
        extra = (
            {"chat_template_kwargs": {"enable_thinking": False}}
            if "qwen3" in self.model.lower()
            else {}
        )
        r = self.client.chat.completions.create(
            model=self.model,
            temperature=0,
            messages=messages,
            **({} if self.customer else dict(max_tokens=self.a.max_tokens, seed=self.a.seed)),
            extra_body=extra or None,
        )
        self.usage["calls"] += 1
        if r.usage:
            self.usage.update(
                prompt_tokens=r.usage.prompt_tokens,
                completion_tokens=r.usage.completion_tokens,
            )
        return r

    def batch_inference(self, batch, *_):
        return [self.complete(x["messages"]) for x in batch]

    def text(self, messages):
        return (self.complete(messages).choices[0].message.content or "").strip()


def args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--benchmark", required=True, choices=METHODS)
    p.add_argument("--suite", choices=["full", "paper", "strat90", "no-rapidapi"])
    p.add_argument("--split", choices=["dev", "blind"], help="Use the frozen schema-research-v1 split")
    p.add_argument("--method", default=None)
    p.add_argument("--domain", default="all")
    p.add_argument("--task-id")
    p.add_argument("--limit", type=int)
    p.add_argument("--shard", default="0/1", help="zero-based index/count")
    p.add_argument("--seed", type=int, default=300)
    p.add_argument("--max-steps", type=int, default=150)
    p.add_argument("--max-tokens", type=int, default=1024)
    p.add_argument("--timeout", type=int, default=240)
    p.add_argument("--model", default=os.getenv("SLM_MODEL_NAME", "qwen3-8b"))
    p.add_argument(
        "--model-revision", default=os.getenv("MODEL_REVISION", "unconfirmed")
    )
    p.add_argument("--user-revision", default=os.getenv("USER_REVISION", "unconfirmed"))
    p.add_argument(
        "--tool-interface",
        choices=["text", "native", "unknown"],
        default=os.getenv("TOOL_INTERFACE", "unknown"),
    )
    p.add_argument("--precision", default=os.getenv("MODEL_PRECISION", "unconfirmed"))
    p.add_argument(
        "--base-url", default=os.getenv("SLM_BASE_URL", "http://127.0.0.1:8000/v1")
    )
    p.add_argument("--user-model", default=os.getenv("USER_MODEL", "deepseek-v4-flash"))
    p.add_argument("--user-url", default=os.getenv("USER_BASE_URL", "https://api.deepseek.com/v1"))
    p.add_argument("--user-timeout", type=int, default=120)
    p.add_argument("--schema-root", type=Path, default=ROOT / "code/schemas", help="bundle of SchemaGen outputs")
    p.add_argument("--schema", choices=["compiled"], default=None)
    p.add_argument("--scheduler", choices=["full", "base", "fixed", "schema_order"])
    p.add_argument("--solo", action="store_true")
    p.add_argument("--protocol", choices=["visible", "legacy"], default="visible")
    p.add_argument("--out", type=Path)
    p.add_argument(
        "--check",
        action="store_true",
        help="Load real environments without model requests",
    )
    p.add_argument("--list", action="store_true")
    p.add_argument("--retry-errors", action="store_true")
    p.add_argument(
        "--keep-going", action="store_true", help="Continue after infrastructure errors"
    )
    a = p.parse_args()
    a.schema_root = a.schema_root.resolve()
    b = a.benchmark
    default_suite = "no-rapidapi" if b == "toolsandbox" else "full"
    a.suite = a.suite or default_suite
    if a.split and (b == "alfworld" or a.suite != default_suite):
        p.error("--split applies to the main tau2, sopbench and no-rapidapi toolsandbox suites")
    if a.suite == "no-rapidapi" and b != "toolsandbox":
        p.error("no-rapidapi is a ToolSandbox suite")
    if b == "tau2":
        a.judge_model = os.getenv("TAU2_JUDGE_MODEL", "openai/responses/gpt-6.2-sol")
    a.method = a.method or METHODS[b][0]
    if (a.scheduler or (b == "tau2" and a.method == "lightwm-ablation")) and not (
        b == "tau2"
        and (a.scheduler == "base" or a.domain == "telecom" or a.suite == "strat90")
        and not a.solo
        and (not a.scheduler or a.method == "schemaflex")
    ):
        p.error("Scheduler and Telecom ablation require Telecom dialogue")
    if a.method not in METHODS[b]:
        p.error("Available methods: " + ", ".join(METHODS[b]))
    if a.method == "eca" and (a.domain != "retail" or a.scheduler):
        p.error("The ECA experiment requires --domain retail and its own action selector")
    if a.suite == "strat90" and b != "tau2":
        p.error("strat90 is for Telecom")
    if a.solo and not (
        b == "tau2"
        and a.method in ("schemaflex", "direct")
        and (a.domain == "telecom" or a.suite == "strat90")
    ):
        p.error("Solo requires Telecom and schemaflex or direct")
    if a.method == "schemaflex":
        a.schema = "compiled"
        if b == "tau2" and not a.solo:
            a.scheduler = a.scheduler or "base"
    elif a.schema:
        p.error("--schema applies to SchemaFlex")
    if a.protocol == "legacy" and not (
        b == "sopbench" and a.method == "schemaflex" and a.suite == "paper"
    ):
        p.error("Legacy mirror is restricted to SOPBench paper SchemaFlex")
    if (
        min(a.max_steps, a.max_tokens, a.user_timeout, a.timeout, a.limit if a.limit is not None else 1)
        < 1
    ):
        p.error("Positive budgets required")
    for url in (a.user_url, a.base_url):
        u = urlsplit(url)
        if (
            u.scheme not in ("http", "https")
            or not u.hostname
            or u.username
            or u.password
            or u.query
            or u.fragment
        ):
            p.error("Use a clean endpoint URL without credentials or query parameters")
    return a


def main():
    a = args()
    b = a.benchmark
    all_ids = tasks(a)
    idx, n = map(int, a.shard.split("/"))
    if not 0 <= idx < n:
        raise SystemExit("Invalid shard")
    selected = list(enumerate(all_ids))[idx::n]
    if not selected:
        raise SystemExit("Empty shard")
    if a.list:
        print(
            json.dumps(
                dict(
                    total=len(all_ids),
                    shard=len(selected),
                    domains=collections.Counter(d for _, (d, k) in selected),
                ),
                indent=2,
            )
        )
        return
    pin = verify(b)
    os.environ.update(SF_SEED=str(a.seed), SF_SUITE=a.suite)
    prepare(a, selected[0][1][0])
    import bridge

    if a.check:
        by_domain = collections.defaultdict(list)
        for _, (domain, key) in selected:
            by_domain[domain].append(key)
        for d, ids in by_domain.items():
            prepare(a, d)
            count = bridge.check(d, ids, a.scheduler, a.method, a.model) if b == "tau2" else bridge.check(d, ids)
            print(f"{b}/{d} OK {count}")
        return
    if b != "alfworld" and not a.solo and not os.getenv("USER_API_KEY"):
        raise SystemExit("Set USER_API_KEY for the customer simulator.")
    meta = {
        k: v
        for k, v in vars(a).items()
        if k
        not in (
            "out",
            "shard",
            "keep_going",
            "retry_errors",
            "schema_root",
            "base_url",
            "user_url",
            "check",
            "list",
        )
    }
    # Keep endpoint credentials out of manifests, but detect incompatible changes on resume.
    meta["endpoint_hashes"] = [
        digest(x)
        for x in (
            a.base_url,
            a.user_url,
        )
    ]
    if b == "tau2":
        meta["judge_endpoint_hash"] = digest(os.getenv("TAU2_JUDGE_BASE_URL") or os.getenv("OPENAI_API_BASE"))
    if a.method in ("schemaflex", "eca"):
        folders = ({d + "_compiled" for d, _ in all_ids}
                   if b == "tau2" else {b + "_compiled"})
        meta["schema_sha256"] = {
            str(p.relative_to(a.schema_root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for folder in sorted(folders) for p in sorted((a.schema_root / folder).glob("*.json"))
        }
    meta["lock_sha256"] = hashlib.sha256(
        (ROOT / "environments" / b / "requirements.lock").read_bytes()
    ).hexdigest()
    meta["source_hash"] = digest(
        {
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for folder in ["scripts", "code", "configs"]
            for p in (ROOT / folder).rglob("*")
            if p.is_file() and p.suffix in (".py", ".json", ".sh")
        }
    )
    meta.update(
        upstream=pin,
        task_hash=digest(all_ids),
        runner=git("rev-parse", "HEAD")
        if (ROOT / ".git").exists()
        and subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"], capture_output=True
        ).returncode
        == 0
        else "working-tree",
        env={
            k: v
            for k, v in os.environ.items()
            if k.startswith("SCHEMAFLEX_")
            and k not in ("SCHEMAFLEX_SPEC_DIR", "SCHEMAFLEX_TS_SPEC_DIR", "SCHEMAFLEX_SOP_SPEC_DIR")
            and not any(
                x in k
                for x in ("KEY", "TOKEN", "URL", "BASE", "SECRET", "LOG", "TRACE")
            )
        },
    )
    out = a.out or ROOT / "runs" / b / (a.method + "-" + digest(meta)[:12])
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"config": meta, "tasks": all_ids}
    print("Run directory", out, flush=True)
    with (out / ".manifest.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (out / "manifest.json").exists() and digest(
            read(out / "manifest.json")
        ) != digest(manifest):
            raise SystemExit("Refusing to mix protocols. Select a new --out.")
        write(out / "manifest.json", manifest)
    errors = 0
    for i, (d, key) in selected:
        prepare(a, d)
        work = out / f"{i:06d}"
        work.mkdir(exist_ok=True)
        with (work / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            target = work / "result.json"
            if target.exists():
                previous = read(target)
                if previous["status"] == "ok":
                    continue
                if not a.retry_errors:
                    errors += 1
                    continue
                target.replace(work / f"error-{time.time_ns()}.json")
            random.seed(a.seed)
            started = time.monotonic()
            record = dict(index=i, domain=d, task=key, seed=a.seed)
            try:
                remote = Remote(a) if b in ("sopbench", "alfworld") else None
                if b == "sopbench":
                    remote.user = Remote(a, customer=True)
                result = bridge.run(a, d, key, work, remote)
                record.update(result, status="ok")
            except Exception as exc:
                errors += 1
                detail = str(exc)[:1200]
                for var, val in os.environ.items():
                    if (
                        val
                        and len(val) > 5
                        and any(
                            w in var for w in ("KEY", "TOKEN", "SECRET", "PASSWORD")
                        )
                    ):
                        detail = detail.replace(val, "[redacted]")
                record.update(status="error", error=type(exc).__name__ + ": " + detail)
            record["seconds"] = round(time.monotonic() - started, 3)
            write(target, record)
            print(
                i,
                d,
                key,
                record["status"],
                record.get("reward", record.get("error")),
                flush=True,
            )
            if record["status"] == "error" and not a.keep_going:
                break
    if errors:
        raise SystemExit(
            f"{errors} infrastructure errors. Repair and rerun with --retry-errors."
        )


if __name__ == "__main__":
    main()
