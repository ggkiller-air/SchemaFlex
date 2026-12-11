"""Compare outcomes and progress on the preceding, fixed feedback failure cohorts."""
import csv
from pathlib import Path
import argparse


def load(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def summarize(root, previous, arms):
    tasks = load(root/"tasks.csv")
    actions = load(root/"actions.csv")
    old_stages = load(previous/"actions.csv")
    old_fails = load(Path(__file__).resolve().parent.parent/"failure-clusters"/"paired.csv")
    frozen = {"unfocused": set(), "incomplete": set()}
    for row in old_fails:
        if row["arm"] == "discover" and row["split"] == "feedback" and row["cluster"] == "no_matching_proposal":
            key = next(x for x in old_stages if x["task"]==row["task"] and x["exact_written"]=="0")
            cohort = "unfocused" if row["first_unmatched_order_focused"] == "0" else "incomplete"
            frozen[cohort].add((row["task"],key["reference_position"]))
    columns = ["target_read","target_focused","target_proposed","exact_proposed","exact_written"]
    for arm in arms:
        for group in ["feedback","heldout","all"]:
            sub=[x for x in tasks if x["arm"]==arm and (group=="all" or x["split"]==group)]
            ops=[x for x in actions if x["arm"]==arm and (group=="all" or x["split"]==group)]
            print(arm,group,"wins",sum(int(x["score"]) for x in sub),len(sub),
                  "stages",[sum(int(x[k] or 0) for x in ops) for k in columns],
                  "denominators",sum(x["target_read"]!="" for x in ops),len(ops))
        for cohort,keys in frozen.items():
            obs=[x for x in actions if x["arm"]==arm and (x["task"],x["reference_position"]) in keys]
            print(arm,cohort,len(obs),[sum(int(x[k] or 0) for x in obs) for k in columns])
        if arm != "control" and "control" in arms:
            scores = {x["task"]: x["score"] for x in tasks if x["arm"] == arm}
            control = {x["task"]: x["score"] for x in tasks if x["arm"] == "control"}
            paired = scores.keys() & control.keys()
            gained = [k for k in paired if scores[k] == "1" and control[k] == "0"]
            lost = [k for k in paired if scores[k] == "0" and control[k] == "1"]
            print(arm, "paired", len(paired), "gain", sorted(gained,key=int), "loss", sorted(lost,key=int))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    p.add_argument("previous",type=Path)
    p.add_argument("arms",nargs="+")
    a=p.parse_args()
    summarize(a.root,a.previous,a.arms)
