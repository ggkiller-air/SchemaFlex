"""Measure the stages reached for the same reference mutations in frozen Retail runs."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[5]
GROUPS = HERE.parent.parent / "gpt62-v1" / "dev-groups.csv"
REFERENCE = ROOT / "benchmark/tau2/data/tau2/domains/retail/tasks.json"
WRITES = ("modify_", "return_", "exchange_", "cancel_")


def signature(name, args):
    return name, json.dumps(args, sort_keys=True)


def inspect(folder, task, group):
    r = json.loads((folder / "result.json").read_text())
    assert r["status"] == "ok" and r["task"] == task["id"]
    states = [json.loads(line) for line in (folder / "states.jsonl").read_text().splitlines()]
    calls = {c["id"]: c for m in r["trace"] for c in m.get("tool_calls") or []}
    receipts = [(calls[m["id"]], m) for m in r["trace"] if m["role"] == "tool"]
    reports = []
    count_reads = []
    for i, st in enumerate(states):
        if st.get("focus_read"):
            profile = st["facts"]["profile"]["value"]
            assert profile["user_id"] == st["facts"]["authenticated_user_id"]["value"]
            assert st["focus_read"] in profile["orders"]
            assert json.loads(st["dispatched"]) == {"tool": "get_order_details", "arguments": {"order_id": st["focus_read"]}}
        if st.get("draft") == "confirmed":
            prior = states[i-1]["pending_proposal"]
            dispatched = json.loads(st["dispatched"])
            assert prior and dispatched == {"tool": prior["tool"], "arguments": prior["arguments"]}
        query = st.get("count_query")
        if query:
            dispatched = json.loads(st["dispatched"])
            assert dispatched == {"tool": "get_product_details", "arguments": {"product_id": query["product"]}}
            count_reads.append(query)
        report = st.get("count_report")
        if report:
            assert any(q["product"] == report["product"] and q["question"] == report["question"] for q in count_reads)
            matches = []
            for call, message in receipts:
                if call["name"]=="get_product_details" and call["arguments"]["product_id"]==report["product"] and not message.get("error"):
                    product = json.loads(message["content"])
                    matches.append((product["name"],sum(v["available"] is True for v in product["variants"].values())))
            assert (report["name"], report["available"]) in matches
            assert st["dispatched"].startswith(f"There are {report['available']} {report['name']} variants currently available.")
            assert any(m["role"]=="assistant" and m.get("content")==st["dispatched"] for m in r["trace"])
            reports.append(report)
    reads = {c["arguments"]["order_id"] for c,m in receipts if c["name"] == "get_order_details" and not m.get("error")}
    active = set()
    for s in states:
        order = s["facts"].get("order", {}).get("value")
        if isinstance(order, dict):
            active.add(order.get("order_id"))
    proposed = [s["pending_proposal"] for s in states if s.get("pending_proposal")]
    offered = {signature(c["tool"], c["arguments"]) for c in proposed}
    successful = Counter(signature(c["name"], c["arguments"]) for c,m in receipts if not m.get("error"))
    rows = []
    for ix, ac in enumerate(task["evaluation_criteria"].get("actions") or []):
        name, args = ac["name"], ac["arguments"]
        if not name.startswith(WRITES):
            continue
        key = signature(name, args)
        submitted = int(successful[key] > 0)
        successful[key] -= submitted
        target = args.get("order_id")
        offered_target = any(c["tool"] == name and c["arguments"].get("order_id") == target for c in proposed)
        rows.append(dict(task=task["id"], split=group, reference_position=ix, operation=name,
                         target_read=int(target in reads) if target else "", target_focused=int(target in active) if target else "",
                         target_proposed=int(offered_target), exact_proposed=int(key in offered), exact_written=submitted))
    return dict(task=task["id"], split=group, score=int(r["reward"]==1), turns=len(states),
                focus_reads=sum(bool(s.get("focus_read")) for s in states),
                focus_targets=len({s["focus"]["target"] for s in states if s.get("focus") and s["focus"]["target"] != "ABSTAIN"}),
                drafts=sum(bool(s.get("draft")) for s in states),
                count_queries=len(count_reads), count_reports=len(reports),
                db_reward=(r["metrics"].get("reward_breakdown") or {}).get("DB",""),
                nl_reward=(r["metrics"].get("reward_breakdown") or {}).get("NL_ASSERTION",""),
                proposals=len(proposed), matches=sum(x["exact_written"] for x in rows)),rows


def write_rows(path, rows):
    with path.open("w") as stream:
        w=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--arms",nargs="+",required=True)
    parser.add_argument("--feedback-only",action="store_true")
    parser.add_argument("--partial",action="store_true")
    opts=parser.parse_args()
    tasks={t["id"]:t for t in json.loads(REFERENCE.read_text())}
    with GROUPS.open() as stream:
        groups=list(csv.DictReader(stream))
    trials, actions = [], []
    for arm in opts.arms:
        for i,g in enumerate(groups):
            if opts.feedback_only and g["partition"]!="feedback":
                continue
            folder=opts.run/arm/"eval-dev"/f"{i:06d}"
            fp=folder/"result.json"
            if opts.partial and (not fp.exists() or json.loads(fp.read_text())["status"]!="ok"):
                continue
            row,rows=inspect(folder,tasks[g["task_id"]],g["partition"])
            trials.append(dict(arm=arm,**row))
            actions.extend(dict(arm=arm,**r) for r in rows)
    opts.out.mkdir(exist_ok=True,parents=True)
    if trials:
        write_rows(opts.out/"tasks.csv",trials)
    if actions:
        write_rows(opts.out/"actions.csv",actions)


if __name__=="__main__":
    main()
