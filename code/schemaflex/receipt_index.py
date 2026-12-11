"""Index successful child lookups within an authenticated parent document."""
import json


class ReceiptIndex:
    def __init__(self, declaration, flow, read_tools):
        self.spec = declaration
        for key in ("owner_fact", "parent_fact"):
            if declaration[key] not in flow.facts:
                raise ValueError(f"Unknown index fact: {declaration[key]}")
        name = declaration["lookup_action"]
        if name not in flow.actions:
            matches = [key for key, rule in flow.actions.items() if rule.get("tool") == name]
            if len(matches) != 1:
                raise ValueError(f"Ambiguous index lookup: {name}")
            name = matches[0]
        self.action = name
        self.tool = flow.actions[name].get("tool")
        self.parameter = declaration["parameter"]
        if self.tool not in read_tools or flow.actions[name].get("bind"):
            raise ValueError("An index lookup needs an unbound public read-only action")
        if not isinstance(declaration["columns"], list) or not all(isinstance(k, str) for k in declaration["columns"]):
            raise ValueError("Index columns must name receipt fields")

    def scope(self, facts):
        def value(key):
            return facts.get(self.spec[key], {}).get("value")
        owner, parent = value("owner_fact"), value("parent_fact")
        if not isinstance(owner, str) or not isinstance(parent, dict) or parent.get(self.spec["parent_owner_key"]) != owner:
            return None, []
        members = parent.get(self.spec["members_key"])
        if not isinstance(members, list) or not all(isinstance(item, str) for item in members):
            return None, []
        return owner, list(dict.fromkeys(members))

    def row(self, content, owner, members, target=None):
        try:
            data = json.loads(content) if isinstance(content, str) else content
        except ValueError:
            return None
        if not isinstance(data, dict) or not owner or data.get(self.spec["owner_key"]) != owner:
            return None
        key = data.get(self.spec["key"])
        if key not in members or (target is not None and key != target):
            return None
        return key, {field: data[field] for field in self.spec["columns"] if field in data}

    def view(self, records, members):
        # Bound the added prompt while retaining each target ID and its leading columns.
        rows = {}
        for key in members[:24]:
            if key in records:
                row = records[key]
                encoded = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
                rows[key] = row if len(encoded) <= 2400 else encoded[:2400] + " [truncated; inspect for full details]"
        return {"observed": rows, "uninspected": [key for key in members if key not in records]}
