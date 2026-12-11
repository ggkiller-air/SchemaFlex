"""Audit fixed, paired Retail runs. Reference actions are used only after execution."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ARMS = ("control", "index", "discover", "repeat", "join", "combined")


def audit_trace(trial):
    result = json.loads((trial / "result.json").read_text())
    states = [json.loads(line) for line in (trial / "states.jsonl").read_text().splitlines()]
    calls = {c["id"]: c for m in result["trace"] for c in m.get("tool_calls") or []}
    answers = [(calls[m["id"]], m) for m in result["trace"] if m["role"] == "tool"]
    reads = Counter(c["arguments"].get("order_id") for c, m in answers if c["name"] == "get_order_details")
    automatic = Counter()
    previous = None
    for state in states:
        if state.get("discovery"):
            facts = {k: v["value"] for k, v in state["facts"].items()}
            dispatched = json.loads(state["dispatched"])
            assert dispatched["tool"] == "get_order_details"
            oid = dispatched["arguments"]["order_id"]
            assert oid in facts["profile"]["orders"] and facts["authenticated_user_id"] == facts["profile"]["user_id"]
            if previous is not None and previous.get("discovery"):
                assert state["facts"].get("order_id") == previous["facts"].get("order_id")
                assert state["facts"].get("order") == previous["facts"].get("order")
            automatic[oid] += 1
        previous = state
    assert not (automatic - reads), f"Automatic lookup missing from trace in {trial}"
    return dict(turns=len(states), auto_reads=sum(automatic.values()),
                product_reads=sum(c["name"] == "get_product_details" for c, m in answers),
                bad_variant=sum(bool(m.get("error")) and "variant not found" in str(m["content"]).lower()
                                for c, m in answers),
                join_blocks=sum(s.get("dispatch_issue", "").startswith(("Select an available, different variant",
                                "Select the original item occurrences", "Collect an original and replacement"))
                                for s in states))


def summarize(run, out, arms):
    out.mkdir(parents=True, exist_ok=True)
    groups = list(csv.DictReader(open("code/schemagen/domains/retail/gpt62-v1/dev-groups.csv")))
    paired = []
    for arm in arms:
        folder = run / arm
        clusters = folder / "clusters.csv"
        subprocess.run([sys.executable, str(HERE / "cluster_failures.py"), str(folder / "eval-dev"),
                        "--include-heldout", "--out", str(clusters)], check=True)
        for i, row in enumerate(csv.DictReader(clusters.open())):
            assert row["task"] == groups[i]["task_id"]
            row.update(arm=arm, **audit_trace(folder / "eval-dev" / f"{i:06d}"))
            paired.append(row)
    with (out / "paired.csv").open("w") as f:
        w = csv.DictWriter(f, fieldnames=list(paired[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(paired)
    for arm in arms:
        for group in ("feedback", "heldout", "all"):
            rows = [r for r in paired if r["arm"] == arm and (group == "all" or r["split"] == group)]
            print(arm, group, len(rows), {
                k: sum(int(r[k]) for r in rows) for k in ("score", "matched_writes", "reference_writes",
                    "inspected_reference_orders", "reference_orders", "auto_reads", "bad_variant", "join_blocks", "turns")
            }, Counter(r["cluster"] for r in rows))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--arms", nargs="+", default=ARMS, choices=ARMS)
    a = p.parse_args()
    summarize(a.run, a.output, a.arms)
