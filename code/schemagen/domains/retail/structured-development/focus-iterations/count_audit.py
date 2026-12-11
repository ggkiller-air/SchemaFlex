"""Summarize the two count arms without treating query frequency as success."""
import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from schemaflex.catalog_count import CatalogCount


def main(root, out):
    with (HERE.parent.parent/"gpt62-v1/dev-groups.csv").open() as fp:
        groups=list(csv.DictReader(fp))
    rows=[]
    for arm in ("focus-count","focus-count-grounded"):
        for i,g in enumerate(groups):
            path=root/arm/"eval-dev"/f"{i:06d}"/"states.jsonl"
            with path.open() as stream:
                for line in stream:
                    s=json.loads(line)
                    r=s.get("count_report")
                    if r:
                        rows.append(dict(arm=arm,split=g["partition"],task=g["task_id"],turn=s["turn"],
                                         product=r["name"],available=r["available"],
                                         question_mentions_product_and_count=int(CatalogCount.explicitly_counted(r["question"],r["name"]))))
    with out.open("w") as stream:
        w=csv.DictWriter(stream,fieldnames=["arm","split","task","turn","product","available",
                                           "question_mentions_product_and_count"],lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


if __name__=="__main__":
    main(Path(sys.argv[1]),Path(sys.argv[2]))
