"""Aggregate only complete, manifest-matched trials unless --partial was requested."""

import argparse, json, collections
from pathlib import Path


def summarize(root):
    manifest = json.loads((root / "manifest.json").read_text())
    tasks = manifest["tasks"]
    by_domain = collections.defaultdict(
        lambda: dict(assigned=0, completed=0, successes=0, errors=0, missing=0)
    )
    for i, (d, key) in enumerate(tasks):
        item = by_domain[d]
        item["assigned"] += 1
        p = root / f"{i:06d}/result.json"
        if not p.exists():
            item["missing"] += 1
            continue
        r = json.loads(p.read_text())
        if (r["domain"], r["task"], r["index"], r["seed"]) != (
            d,
            key,
            i,
            manifest["config"]["seed"],
        ):
            raise ValueError(f"Task or seed mismatch at {p}")
        if r["status"] != "ok":
            item["errors"] += 1
            continue
        item["completed"] += 1
        item["successes"] += int(r["reward"] == 1)
    total = {
        k: sum(group[k] for group in by_domain.values())
        for k in next(iter(by_domain.values()))
    }
    for item in [*by_domain.values(), total]:
        item["success_rate"] = (
            item["successes"] / item["assigned"]
            if item["completed"] == item["assigned"]
            else None
        )
    return dict(total=total, domains=by_domain)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    p.add_argument("--partial", action="store_true")
    a = p.parse_args()
    report = summarize(a.directory)
    print(json.dumps(report, indent=2))
    if report["total"]["success_rate"] is None and not a.partial:
        raise SystemExit(
            "Incomplete run: no official success rate. Resume missing tasks or retry errors."
        )
