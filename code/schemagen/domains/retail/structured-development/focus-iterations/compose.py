"""Reassemble an evaluated Retail schema from the archived GPT-generated declarations."""
import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "failure-clusters"
ARMS = ("control", "focus", "draft", "focus-draft", "focus-count", "focus-count-grounded")


def compose(arm, root):
    schema = json.loads((PREVIOUS / "base.json").read_text())
    schema["receipt_index"] = json.loads((PREVIOUS / "receipt-index.json").read_text())
    schema["order_focus"] = json.loads((HERE / "focus.json").read_text())
    if arm in ("draft", "focus-draft"):
        schema["operation_draft"] = json.loads((HERE / "draft.json").read_text())
    if arm in ("focus-count", "focus-count-grounded"):
        schema["catalog_count"] = json.loads((HERE / "count.json").read_text())
    dest = root / "retail_compiled" / "eca.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(schema, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("arm", choices=ARMS)
    p.add_argument("schema_root", type=Path)
    args = p.parse_args()
    compose(args.arm, args.schema_root)
