"""Prepare a static review or add a trace digest restricted to the registered feedback groups."""
import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from compile_dialogue import inputs
sys.path.insert(0, str(HERE.parents[2]))
from schemaflex.eca import Workflow

IDENTITY = {"ok:find_user_id_by_email", "ok:find_user_id_by_name_zip"}
ACCOUNT_TOOLS = {"get_user_details", "get_order_details", "modify_user_address", "cancel_pending_order",
                 "modify_pending_order_address", "modify_pending_order_items", "modify_pending_order_payment",
                 "exchange_delivered_order_items", "return_delivered_order_items"}


def static_review(ir):
    facts, actions = ir["facts"], ir["actions"]
    tools = inputs("retail")["tools"]
    # Compilation already validated exact parameter names. Here only guard execution is replayed.
    params = {name: set() for name in tools}
    for rule in actions.values():
        if rule["kind"] == "call":
            params[rule["tool"]].update(rule.get("bind", {}))
    flow = Workflow(ir, params)
    identity = set()
    for key in flow.order:
        fact = facts[key]
        if set(fact["from"]) <= IDENTITY or identity.intersection(fact.get("scope", [])):
            identity.add(key)
    gaps, same_guard = [], []
    used = set()
    for name, action in actions.items():
        if action["kind"] != "call":
            continue
        tool = action["tool"]
        used.add(tool)
        receipt_fields = {k for k, f in facts.items() if "ok:" + tool in f["from"]}
        for i, clause in enumerate(action["when"]):
            known = {k for k, v in clause.items() if v != "$missing"} | set(action.get("bind", {}).values())
            if tool in ACCOUNT_TOOLS and not identity.intersection(known):
                gaps.append([name, i])
            if not (set(clause) | known).intersection(receipt_fields) and not action.get("clear"):
                same_guard.append([name, i])
    return {
        "eligible_at_empty_state": list(flow.eligible({})),
        "unrepresented_public_tools": sorted(set(tools) - used),
        "guard_alternatives_without_explicit_identity_evidence": gaps,
        "call_guards_without_a_direct_success_event_dependency_or_clear": same_guard,
        "interpretation": "Pairs are [action, zero-based clause]. These are conservative syntactic "
            "checks for review, not proofs of reachability or policy violation. Inspect indirect "
            "dependencies, partial credentials, retries after errors and guards after tool success."
    }


def episode_evidence(folder, result):
    states = [json.loads(line) for line in (folder / "states.jsonl").read_text().splitlines()]
    messages = [m for m in result["trace"] if m["role"] == "assistant"][1:]
    if len(states) != len(messages):
        raise ValueError(f"Incomplete trace at {folder}")
    actions = [s["selected"] for s in states]
    sample = {0, len(states) - 1}
    empty = next((i for i, s in enumerate(states) if not s["eligible"]), None)
    repeated = next((i for i in range(2, len(actions)) if actions[i] and actions[i-2:i+1] == [actions[i]] * 3), None)
    sample.update(i for i in (empty, repeated) if i is not None)
    counts = Counter(actions)
    return {
        "reward": result["reward"], "termination": result["termination"], "turns": len(states),
        "empty_menus": sum(not s["eligible"] for s in states),
        "tool_errors": sum(bool(m.get("error")) for m in result["trace"] if m["role"] == "tool"),
        "action_counts": counts, "first_actions": actions[:8],
        "examples": [{"turn": i + 1, "eligible": states[i]["eligible"], "chosen": actions[i],
                      "known_fields": sorted(states[i]["facts"])}
                     for i in sorted(sample) if 0 <= i < len(states)],
    }


def feedback(root, schema_path, groups):
    manifest = json.loads((root / "manifest.json").read_text())
    expected = hashlib.sha256(schema_path.read_bytes()).hexdigest()
    part = {r["task_id"]: r["partition"] for r in csv.DictReader(groups.open())}
    tasks = manifest["tasks"]
    if (manifest["config"]["schema_sha256"] != {"retail_compiled/eca.json": expected}
            or any(d != "retail" for d, _ in tasks) or {str(k) for _, k in tasks} != set(part)):
        raise ValueError("Parent schema, domain or development set differs")
    observations = []
    for i, (_, task) in enumerate(tasks):
        if part[str(task)] != "feedback":
            continue
        folder = root / f"{i:06d}"
        result = json.loads((folder / "result.json").read_text())
        if result["status"] != "ok" or result["task"] != task or result["index"] != i:
            raise ValueError(f"Unscored or misaligned feedback episode {i}")
        observations.append(episode_evidence(folder, result))
    return observations


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("parent", type=Path, help="schema generation directory")
    p.add_argument("--round", type=int, required=True)
    p.add_argument("--eval", type=Path, help="parent's evaluation directory for feedback review")
    p.add_argument("--groups", type=Path, default=HERE / "gpt62-v1/dev-groups.csv")
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    schema = a.parent / "workflow_ir.json"
    ir = json.loads(schema.read_text())
    review = {"round": a.round, "static_review": static_review(ir)}
    if a.eval:
        review["observations"] = feedback(a.eval, schema, a.groups)
    a.out.write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
