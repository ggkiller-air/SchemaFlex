"""Build a typed proposal after an eligible preparation action is selected."""
import json

from schemaflex.eca import selection_schema


class OperationDraft:
    def __init__(self, spec, flow, writes, reads):
        self.spec = spec
        self.reads = reads
        self.operations = {}
        for prepare, execute in spec["operations"].items():
            first = flow.actions[prepare]
            second = flow.actions[execute]
            if first["kind"] != "ask" or second.get("tool") not in writes:
                raise ValueError(f"Invalid prepare/write mapping: {prepare}, {execute}")
            # The preparation must enforce the same business preconditions as execution.
            # Only a receipt of consent to this preparation may be deferred to exact proposal acceptance.
            def conditions(clauses, expected):
                result = []
                for clause in clauses:
                    plain = dict(clause)
                    for name, value in clause.items():
                        if value == expected and flow.facts[name]["from"] == ["reply:" + prepare]:
                            del plain[name]
                    result.append(plain)
                return result
            if conditions(first["when"], "$missing") != conditions(second["when"], True):
                raise ValueError(f"Preparation and execution business guards differ: {prepare}")
            self.operations[prepare] = second
        if not self.operations or not set(spec["evidence_facts"]) <= flow.facts.keys():
            raise ValueError("Invalid draft evidence or empty operation map")

    def select(self, agent, action, menu, state, previous_issue):
        rule = self.operations[action]
        tool = rule["tool"]
        params = agent.params[tool]
        choices = {k: v for k, v in menu.items() if v.get("tool") in self.reads}
        choices["ask_customer"] = {"kind": "ask", "instruction": "Ask for a specific missing or ambiguous input."}
        choices["prepare_call"] = {"kind": "call", "instruction": rule["instruction"], "tool": tool,
                                   "bound": rule.get("bind", {}), "parameters": params["properties"],
                                   "required": params.get("required", [])}
        evidence = {}
        for name in self.spec["evidence_facts"]:
            if name in state.facts:
                value = state.facts[name]["value"]
                encoded = json.dumps(value, ensure_ascii=False)
                evidence[name] = value if len(encoded) <= 5500 else encoded[:5500]
        payload = {"operation": tool, "preparation": menu[action]["instruction"], "evidence": evidence,
                   "recent": state.recent, "customer_requests": state.customer_requests,
                   "previous_issue": previous_issue, "actions": choices}
        if agent.receipt_index:
            _, members = agent.receipt_index.scope(state.facts)
            payload["account_index"] = agent.receipt_index.view(state.indexed_rows, members)
        return agent.ask_json(self.spec["instruction"], payload, "eca_draft", selection_schema(choices))
