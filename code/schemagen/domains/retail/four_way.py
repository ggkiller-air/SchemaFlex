"""Aggregate four paired Retail development runs and their group-held-out comparison."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from compare import decisions
from aggregate import summarize

ARMS = ("direct", "structured", "static-r2", "feedback-r2")


def authentication(trace):
    names = {}
    verified = False
    early_order = False
    for message in trace:
        for call in message.get("tool_calls") or []:
            names[call["id"]] = call["name"]
            if call["name"] == "get_order_details" and not verified:
                early_order = True
        if message["role"] == "tool" and not message.get("error"):
            if names.get(message["id"], "").startswith("find_user_id_"):
                verified = True
    return int(verified), int(early_order)


def check_dispatch(states, trace, trial):
    turns = [m for m in trace if m["role"] == "assistant"][1:]
    if len(states) != len(turns):
        raise ValueError(f"Incomplete state log at {trial}")
    for state, message in zip(states, turns):
        dispatched = state["dispatched"]
        calls = message.get("tool_calls") or []
        if calls:
            matches = len(calls) == 1 and json.loads(dispatched) == {
                "tool": calls[0]["name"], "arguments": calls[0]["arguments"]}
        else:
            matches = dispatched == message["content"]
        if not matches:
            raise ValueError(f"Dispatched action differs at {trial}, turn {state['turn']}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("--groups", type=Path, default=Path(__file__).parent / "gpt62-v1/dev-groups.csv")
    p.add_argument("--csv", type=Path, required=True)
    args = p.parse_args()
    groups = {r["task_id"]: r for r in csv.DictReader(args.groups.open())}
    rows = {}
    reference = None
    for arm in ARMS:
        folder = args.root / arm / "eval-dev"
        manifest = json.loads((folder / "manifest.json").read_text())
        config = {k: v for k, v in manifest["config"].items() if k != "schema_sha256"}
        protocol = (manifest["tasks"], config)
        if reference is not None and protocol != reference:
            raise ValueError(f"Different evaluation protocol for {arm}")
        reference = protocol
        if summarize(folder)["total"]["completed"] != len(groups) or len(manifest["tasks"]) != len(groups):
            raise ValueError(f"Incomplete {arm}")
        for i, (domain, task) in enumerate(manifest["tasks"]):
            if domain != "retail":
                raise ValueError(domain)
            trial = folder / f"{i:06d}"
            result = json.loads((trial / "result.json").read_text())
            row = rows.setdefault(task, groups[str(task)].copy())
            states = [json.loads(s) for s in (trial / "states.jsonl").read_text().splitlines()]
            _, calls = decisions(result)
            check_dispatch(states, result["trace"], trial)
            verified, early_order = authentication(result["trace"])
            row.update({arm + "_score": int(result["reward"] == 1), arm + "_tool_calls": len(calls),
                        arm + "_authenticated": verified, arm + "_order_before_auth": early_order,
                        arm + "_empty_menus": sum(not s["eligible"] for s in states),
                        arm + "_invalid_dispatch": sum(bool(s["eligible"]) and not s["selected"] for s in states),
                        arm + "_write_calls": sum(n.startswith(("modify_", "cancel_", "exchange_", "return_")) for n in calls),
                        arm + "_termination": result["termination"]})
    with args.csv.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(next(iter(rows.values()))), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows.values())
    for partition in ("all", "feedback", "heldout"):
        subset = [r for r in rows.values() if partition == "all" or r["partition"] == partition]
        print(partition, len(subset), {a: sum(r[a + "_score"] for r in subset) for a in ARMS})
        for left, right in ((ARMS[0], ARMS[1]), (ARMS[1], ARMS[2]), (ARMS[2], ARMS[3])):
            print(left, right, dict(Counter((r[left + "_score"], r[right + "_score"]) for r in subset)))


if __name__ == "__main__":
    main()
