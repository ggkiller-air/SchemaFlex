"""Locate the first unmatched reference mutation in a completed Retail experiment."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path

WRITES = ("modify_", "return_", "cancel_", "exchange_")
VARIANT_WRITES = {"exchange_delivered_order_items", "modify_pending_order_items"}
GROUPS = Path("code/schemagen/domains/retail/gpt62-v1/dev-groups.csv")
TASKS = Path("benchmark/tau2/data/tau2/domains/retail/tasks.json")


def signature(action):
    return action["name"], json.dumps(action["arguments"], sort_keys=True)


def operation_target(name, arguments):
    return name, arguments.get("order_id", arguments.get("user_id"))


def classify(solved, missing, receipts, writes, orders, proposals):
    if solved:
        return "solved", ""
    if not missing:
        return "other_reward_or_side_effect", ""
    if not any(c["name"] == "get_user_details" and not m.get("error") for c, m in receipts):
        return "no_profile", ""
    first = missing[0]
    target = first["arguments"].get("order_id")
    if target and target not in orders:
        return "target_order_unread", ""
    key = operation_target(first["name"], first["arguments"])
    attempts = [m for c, m in writes if operation_target(c["name"], c["arguments"]) == key]
    if any(not m.get("error") for m in attempts):
        return "different_write_arguments", ""
    if attempts:
        return "write_rejected", str(attempts[0]["content"])[:140]
    if any(operation_target(p["tool"], p["arguments"]) == key for p in proposals):
        return "proposal_not_submitted", ""
    return "no_matching_proposal", ""


def inspect(trial, task, group):
    result = json.loads((trial / "result.json").read_text())
    assert result["status"] == "ok" and result["task"] == group["task_id"]
    trace = result["trace"]
    calls = {c["id"]: c for m in trace for c in m.get("tool_calls") or []}
    receipts = [(calls[m["id"]], m) for m in trace if m["role"] == "tool"]
    orders = {c["arguments"].get("order_id") for c, m in receipts if
              c["name"] == "get_order_details" and not m.get("error")}
    writes = [(c, m) for c, m in receipts if c["name"].startswith(WRITES)]
    expected = [c for c in task["evaluation_criteria"].get("actions") or [] if c["name"].startswith(WRITES)]
    success = Counter(signature(c) for c, m in writes if not m.get("error"))
    unmatched = []
    for action in expected:
        key = signature(action)
        if success[key]:
            success[key] -= 1
        else:
            unmatched.append(action)
    targets = {c["arguments"]["order_id"] for c in expected if "order_id" in c["arguments"]}
    states = [json.loads(line) for line in (trial / "states.jsonl").read_text().splitlines()]
    proposals = [s["pending_proposal"] for s in states if s.get("pending_proposal")]
    solved = result["reward"] == 1
    cluster, error = classify(solved, unmatched, receipts, writes, orders, proposals)
    focused = selected = ""
    if unmatched and (target := unmatched[0]["arguments"].get("order_id")):
        on_target = [s for s in states if isinstance(s["facts"].get("order", {}).get("value"), dict)
                     and s["facts"]["order"]["value"].get("order_id") == target]
        focused = int(bool(on_target))
        selected = int(any(s["selected"] == "propose_" + unmatched[0]["name"] for s in on_target))
    variants = sum(a["name"] in VARIANT_WRITES for a in expected)
    return dict(task=result["task"], split=group["partition"], score=int(solved), cluster=cluster,
                first_unmatched=unmatched[0]["name"] if unmatched else "", tool_error=error,
                reference_orders=len(targets), inspected_reference_orders=len(targets & orders),
                reference_writes=len(expected), matched_writes=len(expected) - len(unmatched),
                successful_order_reads=len(orders), write_calls=len(writes),
                write_errors=sum(bool(m.get("error")) for _, m in writes),
                first_unmatched_order_focused=focused, first_unmatched_preparation_selected=selected,
                variant_reference_writes=variants,
                variant_matched_writes=variants - sum(a["name"] in VARIANT_WRITES for a in unmatched))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--include-heldout", action="store_true")
    args = parser.parse_args()
    tasks = {task["id"]: task for task in json.loads(TASKS.read_text())}
    with GROUPS.open() as stream:
        groups = list(csv.DictReader(stream))
    rows = [inspect(args.run / f"{i:06d}", tasks[g["task_id"]], g) for i, g in enumerate(groups)
            if args.include_heldout or g["partition"] == "feedback"]
    with args.out.open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(dict(Counter(r["cluster"] for r in rows)))


if __name__ == "__main__":
    main()
