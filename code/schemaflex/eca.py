"""Event-sourced facts and guarded actions. No benchmark or model dependencies."""
import json
from graphlib import TopologicalSorter


def known(value):
    return value is not None and value != "" and value != [] and value != {}


def equal(left, right):
    return type(left) is type(right) and left == right


def matches(test, value):
    if test == "$missing":
        return not known(value)
    if test == "$known":
        return known(value)
    return known(value) and equal(test, value)


class Workflow:
    def __init__(self, spec, tools):
        self.facts = spec["facts"]
        self.actions = spec["actions"]
        if not self.facts or not self.actions:
            raise ValueError("Empty ECA schema")
        sources = {"user"} | {"ok:" + t for t in tools} | {"error:" + t for t in tools}
        for action_id, rule in self.actions.items():
            kind, when = rule["kind"], rule["when"]
            if kind not in ("ask", "reply", "finish", "call") or not rule["instruction"]:
                raise ValueError(f"Invalid action {action_id}")
            if kind in ("ask", "reply", "finish"):
                sources.add("reply:" + action_id)
            if "confirm_before_call" in rule and (kind != "call" or not isinstance(rule["confirm_before_call"], str) or not rule["confirm_before_call"].strip()):
                raise ValueError(f"Invalid proposal title in {action_id}")
            bindings = rule.get("bind", {})
            if kind == "call":
                params = tools.get(rule.get("tool"))
                if params is None or set(bindings) - set(params):
                    raise ValueError(f"Unknown tool or parameter in {action_id}")
            elif bindings or "tool" in rule:
                raise ValueError(f"Tool on a dialogue action: {action_id}")
            if not isinstance(when, list) or not when:
                raise ValueError(f"Expected a disjunction in {action_id}")
            for clause in when:
                if not isinstance(clause, dict) or set(clause) - self.facts.keys():
                    raise ValueError(f"Unknown condition in {action_id}")
                if any(type(v) not in (bool, str, int, float) for v in clause.values()):
                    raise ValueError(f"Invalid condition value in {action_id}")
                if kind == "finish" and not any(v != "$missing" for v in clause.values()):
                    raise ValueError(f"Completion needs positive evidence: {action_id}")
            if (set(bindings.values()) | set(rule.get("clear", []))) - self.facts.keys():
                raise ValueError(f"Unknown fact in {action_id}")
        dependencies = {}
        for name, fact in self.facts.items():
            if not fact["description"] or not fact["from"] or set(fact["from"]) - sources:
                raise ValueError(f"Unknown or empty event sources for {name}")
            selectors = fact.get("read", {})
            if not isinstance(selectors, dict):
                raise ValueError(f"Expected tool result selectors for {name}")
            for source, selector in selectors.items():
                if not source.startswith("ok:") or source not in fact["from"] or not isinstance(selector, dict):
                    raise ValueError(f"Invalid result source for {name}")
                if selector.get("received") is True and set(selector) == {"received"}:
                    continue
                if (set(selector) != {"path"} or not isinstance(selector["path"], list)
                        or not all(isinstance(k, str) and k for k in selector["path"])):
                    raise ValueError(f"Invalid result selector for {name}")
            depends = fact.get("scope", [])
            if set(depends) - self.facts.keys():
                raise ValueError(f"Unknown scope for {name}")
            dependencies[name] = depends
        self.order = tuple(TopologicalSorter(dependencies).static_order())

    def writable(self, events):
        return {k: v["description"] for k, v in self.facts.items() if events.intersection(v["from"]) and not events.intersection(v.get("read", {}))}

    def ingest(self, state, events, observation, proposals, turn, tool_result=None):
        """Apply quoted, source-authorized writes in dependency order; invalidate old scopes."""
        old = {k: record["value"] for k, record in state.items()}
        payload = tool_result
        if isinstance(payload, str) and payload.lstrip().startswith(("{", "[", '"')):
            try:
                payload = json.loads(payload)
            except ValueError:
                pass
        changed = set()
        for name in self.order:
            fact = self.facts[name]
            scope = fact.get("scope", [])
            invalidated = bool(changed.intersection(scope))
            if invalidated:
                state.pop(name, None)
            write = proposals.get(name)
            permitted = events.intersection(fact["from"])
            mapped = events.intersection(fact.get("read", {}))
            if mapped:
                source = next(iter(mapped))
                selector = fact["read"][source]
                value = True if "received" in selector else payload
                for key in selector.get("path", []):
                    value = value.get(key) if isinstance(value, dict) else None
                if known(value) and all(k in state for k in scope):
                    state[name] = dict(value=value, events=[source], selector=selector,
                                       quote=observation[:160], turn=turn)
                else:
                    state.pop(name, None)
            elif permitted and isinstance(write, dict):
                quote = write.get("quote")
                has_evidence = isinstance(quote, str) and bool(quote.strip()) and quote in observation
                # A reply to an earlier proposal cannot authorize a newly selected object.
                anchored_reply = any(e.startswith("reply:") for e in permitted)
                if has_evidence and not (invalidated and anchored_reply):
                    value = write.get("value")
                    if not known(value):
                        state.pop(name, None)
                    elif all(k in state for k in scope):
                        state[name] = dict(value=value, events=sorted(permitted), quote=quote, turn=turn)
            current = state.get(name, {}).get("value")
            if invalidated or not equal(current, old.get(name)):
                changed.add(name)

    def clear(self, state, names):
        removed = set(names)
        for key in self.order:
            if key in removed or removed.intersection(self.facts[key].get("scope", [])):
                state.pop(key, None)
                removed.add(key)

    def eligible(self, state):
        values = {key: item["value"] for key, item in state.items()}
        return {
            name: rule for name, rule in self.actions.items()
            if all(f in values for f in rule.get("bind", {}).values())
            and any(all(matches(v, values.get(k)) for k, v in clause.items()) for clause in rule["when"])
        }

    def arguments(self, rule, state, proposed):
        return {**proposed, **{key: state[f]["value"] for key, f in rule.get("bind", {}).items()}}


def selection_schema(menu):
    """Describe exactly one dispatchable response using only the current menu."""
    branches = []

    def branch(names, field, shape):
        return {"type": "object", "properties": {"action": {"enum": names}, field: shape},
                "required": ["action", field], "additionalProperties": False}

    messages = [name for name, action in menu.items() if action["kind"] != "call"]
    if messages:
        branches.append(branch(messages, "message", {"type": "string", "minLength": 1}))
    for name, action in menu.items():
        if action["kind"] == "call":
            bound = action["bound"]
            args = {"type": "object", "additionalProperties": False,
                    "properties": {k: v for k, v in action["parameters"].items() if k not in bound},
                    "required": [k for k in action["required"] if k not in bound]}
            branches.append(branch([name], "arguments", args))
    return branches[0] if len(branches) == 1 else {"anyOf": branches}
