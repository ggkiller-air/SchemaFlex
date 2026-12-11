"""Ground paired replacement identifiers in read-only product receipts for the active object."""
import re
from collections import Counter


class VariantJoin:
    def __init__(self, spec, flow, read_tools):
        self.spec = spec
        name = spec["lookup_action"]
        matches = [k for k, a in flow.actions.items() if a.get("tool") == name or k == name]
        if len(matches) != 1 or flow.actions[matches[0]].get("tool") not in read_tools:
            raise ValueError("Variant join requires one public product lookup")
        self.lookup = matches[0]
        self.tool = flow.actions[self.lookup]["tool"]
        self.writes = set(spec["tools"])
        self.preparations = set()
        if spec["order_fact"] not in flow.facts:
            raise ValueError("Missing trusted parent for variant join")
        for action, rule in flow.actions.items():
            if rule.get("tool") in self.writes:
                self.preparations.add(action)
                prepare = action.replace("execute_", "propose_", 1)
                if prepare in flow.actions:
                    self.preparations.add(prepare)

    def items(self, facts):
        order = facts.get(self.spec["order_fact"], {}).get("value")
        return order.get(self.spec["order_items"], []) if isinstance(order, dict) else []

    def products_to_read(self, items, arguments, user_text):
        old_ids = arguments.get(self.spec["old_param"], [])
        if not isinstance(old_ids, list):
            old_ids = []
        matched = [i for i in items if i.get(self.spec["old_key"]) in old_ids]
        if not matched:
            matched = [i for i in items if i.get(self.spec["item_name"]) and
                       str(i[self.spec["item_name"]]).lower() in user_text.lower()]
        return list(dict.fromkeys(i[self.spec["product_key"]] for i in (matched or items)
                                  if i.get(self.spec["product_key"])))[:4]

    def validate(self, arguments, items, catalog):
        old = arguments.get(self.spec["old_param"])
        new = arguments.get(self.spec["new_param"])
        if not isinstance(old, list) or not isinstance(new, list) or not old or len(old) != len(new):
            return "Collect an original and replacement item for each requested change."
        original = {i[self.spec["old_key"]]: i[self.spec["product_key"]] for i in items}
        occurrences = Counter(i[self.spec["old_key"]] for i in items)
        for source, target in zip(old, new):
            if not isinstance(source, str) or not isinstance(target, str) or source not in original or occurrences[source] <= 0:
                return "Select the original item occurrences from the active order."
            occurrences[source] -= 1
            variants = catalog.get(original[source], {})
            if source == target or variants.get(target, {}).get(self.spec["available"]) is not True:
                return "Select an available, different variant from the same product as its original item."
        return ""

    def view(self, items, catalog, user_text):
        wanted = set(re.findall(r"\w+", user_text.lower()))
        view = []
        for item in items:
            pid = item.get(self.spec["product_key"])
            variants = catalog.get(pid)
            if variants is None:
                continue
            candidates = []
            for key, row in variants.items():
                if row.get(self.spec["available"]) is not True:
                    continue
                options = row.get(self.spec["options"], {})
                terms = set(re.findall(r"\w+", " ".join(map(str, options.values())).lower()))
                candidates.append((len(terms & wanted), key, options, row.get(self.spec["price"])))
            candidates.sort(key=lambda row: -row[0])
            view.append({"purchased": item, "available_candidates": [r[1:] for r in candidates[:16]],
                         "total_available": len(candidates)})
        return view[:6]
