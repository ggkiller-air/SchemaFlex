"""Compare completed Retail ECA runs, aligning external actions by assistant turn."""
import argparse
import csv
import json
import sys
from collections import Counter
from itertools import zip_longest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "scripts"))
from aggregate import summarize


def decisions(result):
    sequence, calls = [], []
    for msg in result["trace"]:
        if msg["role"] != "assistant":
            continue
        names = [call["name"] for call in msg.get("tool_calls") or []]
        sequence.append("+".join(names) if names else "message")
        calls.extend(names)
    return sequence, calls


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("direct", type=Path)
    p.add_argument("structured", type=Path)
    p.add_argument("--csv", type=Path, required=True)
    args = p.parse_args()
    folders = [args.direct, args.structured]
    manifests = [json.loads((f / "manifest.json").read_text()) for f in folders]
    tasks = manifests[0]["tasks"]
    configs = [{k: v for k, v in m["config"].items() if k != "schema_sha256"} for m in manifests]
    if tasks != manifests[1]["tasks"] or configs[0] != configs[1]:
        raise ValueError("Tasks or execution configurations differ")
    stats = [summarize(f)["total"] for f in folders]
    if any(r["completed"] != len(tasks) for r in stats):
        raise ValueError("Both task sets must be complete")
    counts = Counter()
    rows = []
    for i, (domain, key) in enumerate(tasks):
        row = {"domain": domain, "task_id": key}
        sequences = []
        for label, root in zip(("direct", "structured"), folders):
            trial = root / f"{i:06d}"
            result = json.loads((trial / "result.json").read_text())
            states = [json.loads(line) for line in (trial / "states.jsonl").read_text().splitlines()]
            sequence, calls = decisions(result)
            sequences.append(sequence)
            row[label + "_success"] = int(result["reward"] == 1)
            row[label + "_calls"] = len(calls)
            row[label + "_first_tool"] = calls[0] if calls else ""
            row[label + "_write_calls"] = sum(c.startswith(("cancel_", "modify_", "return_", "exchange_")) for c in calls)
            row[label + "_empty_menu_turns"] = sum(not s["eligible"] for s in states)
            row[label + "_invalid_selection_turns"] = sum(bool(s["eligible"]) and not s["selected"] for s in states)
            row[label + "_termination"] = result["termination"]
        counts[f'{row["direct_success"]}->{row["structured_success"]}'] += 1
        row.update(first_different_turn="", direct_decision="", structured_decision="")
        for turn, (a, b) in enumerate(zip_longest(*sequences, fillvalue="end"), 1):
            if a != b:
                row.update(first_different_turn=turn, direct_decision=a, structured_decision=b)
                break
        rows.append(row)
    with args.csv.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps(dict(direct=stats[0], structured=stats[1], paired=counts), indent=2))


if __name__ == "__main__":
    main()
