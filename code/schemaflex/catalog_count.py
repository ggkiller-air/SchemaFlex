"""Answer whole-product availability counts from verified public lookup results."""
import json
import re


class CatalogCount:
    def __init__(self, spec, flow, read_tools, *, grounded=False):
        self.grounded = grounded
        if "lookup" in spec:
            lookup = spec["lookup"]
            pattern = re.escape(lookup["variants"]) + r"\[\]\.(\w+)\s*==\s*true"
            stock = re.fullmatch(pattern, spec["filter"])
            if not stock or spec["requires_authenticated_user"] is not True:
                raise ValueError("Unsupported availability filter or scope")
            source = spec["source"]
            fields = {}
            for key, prefix in (("order_items", r"\w+\."), ("item_name", r"order_items\[\]\."),
                                ("product_id", r"order_items\[\]\.")):
                field = re.fullmatch(prefix + r"(\w+)", source[key])
                if not field:
                    raise ValueError(f"Unsupported receipt field path: {source[key]}")
                fields[key] = field.group(1)
            spec = {**fields, **lookup, "available": stock.group(1), "detect": spec["detect"]}
        self.spec = spec
        name = spec["product_action"]
        matches = [k for k, v in flow.actions.items() if k == name or v.get("tool") == name]
        if len(matches) != 1:
            raise ValueError("A catalog count requires one product lookup")
        self.action = matches[0]
        self.tool = flow.actions[self.action]["tool"]
        if self.tool not in read_tools or flow.actions[self.action].get("bind"):
            raise ValueError("A catalog count requires an unbound read-only product lookup")

    def candidates(self, index, members):
        products = {}
        for key in members:
            for item in index.get(key, {}).get(self.spec["order_items"], []):
                pid, name = item.get(self.spec["product_id"]), item.get(self.spec["item_name"])
                if isinstance(pid, str) and isinstance(name, str):
                    products[pid] = name
        return products

    @staticmethod
    def explicitly_counted(text, name):
        # Bind the count cue and the catalog noun within one customer clause.
        words = re.findall(r"[a-z0-9]+", name.casefold())
        if not words:
            return False
        product = r"\b" + r"[\W_]*".join(map(re.escape, words)) + r"(?:s|es)?\b"
        for clause in re.split(r"[.?!;\n]|,?\s+and\s+(?:i|we|please)\b", text.casefold()):
            if (re.search(r"\b(how many|number of|count of|total count|total number)\b", clause)
                    and re.search(r"\b(options?|variants?|variations?|styles?|configurations?|varieties)\b", clause)
                    and re.search(product, clause)):
                return True
        return False

    def question(self, agent, state, products):
        if not products or not state.customer_requests:
            return None
        evidence = {"customer_messages": dict(enumerate(state.customer_requests)), "observed_products": products,
                    "previous_answers": state.count_delivered}
        allowed = None
        if self.grounded:
            delivered = {answer["product"] for answer in state.count_delivered}
            allowed = [(pid, i) for pid, name in products.items() if pid not in delivered
                       for i, text in enumerate(state.customer_requests) if self.explicitly_counted(text, name)]
            if not allowed:
                return None
            evidence["eligible_mentions"] = [{"product": pid, "message": i} for pid, i in allowed]
            products = {pid: products[pid] for pid, _ in allowed}
        shape = {"type": "object", "additionalProperties": False, "required": ["product", "message"],
                 "properties": {"product": {"type": "string", "enum": ["NO_QUERY", *products]},
                                "message": {"type": "integer", "enum": list(range(len(state.customer_requests)))}}}
        decision = agent.ask_json(self.spec["detect"] + " Identify the index of the customer's question in message.",
                                  evidence, "eca_count_question", shape)
        pid, i = decision.get("product"), decision.get("message")
        if pid not in products or type(i) is not int or not 0 <= i < len(state.customer_requests):
            return None
        if allowed is not None and (pid, i) not in allowed:
            return None
        request = {"product": pid, "source_name": products[pid], "question": state.customer_requests[i]}
        answered = any(all(old.get(key) == value for key, value in request.items()) for old in state.count_delivered)
        return None if answered else request

    def count(self, raw, request):
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            return None
        if not isinstance(data, dict) or data.get(self.spec["product_id"]) != request["product"]:
            return None
        name = data.get(self.spec["response_name"])
        rows = data.get(self.spec["variants"])
        if not isinstance(name, str) or name != request["source_name"] or not isinstance(rows, dict):
            return None
        if not all(isinstance(v, dict) and type(v.get(self.spec["available"])) is bool for v in rows.values()):
            return None
        return {"name": name, "available": sum(v[self.spec["available"]] for v in rows.values()), **request}
