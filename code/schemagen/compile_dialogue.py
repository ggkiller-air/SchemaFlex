"""Generate Airline and Retail dialogue IR from pinned policies and public tool contracts."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CONTRACT = """Design an executable customer-service workflow for the supplied domain.
Return one JSON object. Its keys are identity_field, identity_label, identity_prompt,
fields (mapping of state field names to type and meaning), init_rules (list of strings),
and steps (ordered list of objects). Each step has name (unique identifier), goal,
when (predicate), tool (exact public tool name, or null to ask the customer),
writes (list of field names), parse (list of instructions interpreting this observation),
done (predicate), and rules (list of instructions to execute the step).
Each predicate is a JSON array of alternatives; each alternative is an array of tests
that must all hold. Each test is [field_name, "==" or "!=", scalar_JSON_value].
For example [[["intent","==","book"],["confirmed","==",true]]] requires both.
Use [[]] for an unconditional entry. Use only top-level declared fields; never use
nested paths. A done predicate must require an actual observation in fields that step
can write. Initially resolved is false, never null. All other fields start unknown
unless stated by the customer. A successful write returns a fresh receipt: record that
receipt, verify it against the requested result and communicate it. Collect the lookup
inputs permitted by the domain's authentication policy, including either retail lookup
method. Keep tool-derived identity, confirmation and receipts unknown at initialization.
Guards must distinguish applicable intents and keep the dialogue moving. A started step
sticks until done. Derive every downstream read from an opening fact or an earlier write.
One action per step. A tool step receives its tool result, a question step receives only
the customer's reply. Every write must be justified by that observation. A step can only
write its own declared fields. No invented defaults. Plan searches and information-only
requests as well as changes. Complete the identity lookup required by policy before account
access. User confirmation must follow a concrete description of the change and precede any
write. Make success and refusal terminal (set resolved); support revalidation from fresh
observations where the API permits it. The identity field is collected before the walk.
Keep the state compact. Use the schema to carry domain rules, including into questions
and tool arguments, since the executor only sees local rules and state. Output raw JSON."""
SOURCES = ("policy", "tools", "types")


def inputs(domain):
    src = ROOT / "benchmark/tau2/src/tau2/domains" / domain
    policy = ROOT / "benchmark/tau2/data/tau2/domains" / domain / "policy.md"
    tools = {}
    for node in ast.walk(ast.parse((src / "tools.py").read_text())):
        if isinstance(node, ast.FunctionDef) and any(
            isinstance(d, ast.Call) and ast.unparse(d.func) == "is_tool" for d in node.decorator_list
        ):
            tools[node.name] = f"{ast.unparse(node.args)} -> {ast.unparse(node.returns)}\n{ast.get_docstring(node)}"
    return {"policy": policy.read_text(), "tools": tools, "types": (src / "data_model.py").read_text()}


def predicate(groups, allowed):
    alternatives = []
    for group in groups:
        tests = []
        for field, operator, value in group:
            if field not in allowed or operator not in ("==", "!="):
                raise ValueError(f"Invalid predicate: {field} {operator}")
            if value == "unknown":
                value = None
            tests.append(f"task_state.{field} {operator} {json.dumps(value)}")
        if not tests:
            return "always"
        alternatives.append(" and ".join(tests))
    if not alternatives:
        raise ValueError("Empty predicate")
    return " or ".join(alternatives)


def compile_ir(domain, ir, tools):
    steps = ir["steps"]
    sequence, subtasks = [], {}
    fields = {**ir["fields"], "resolved": "bool"}
    for step in steps:
        name, tool = step["name"], step["tool"]
        if name in subtasks or (tool is not None and tool not in tools):
            raise ValueError(f"{domain}: invalid step or tool: {name}, {tool}")
        if set(step["writes"]) - fields.keys() or not step["done"]:
            raise ValueError(f"{domain}: check writes and completion predicate of {name}")
        when = predicate(step["when"], fields)
        done = predicate(step["done"], step["writes"])
        if done == "always":
            raise ValueError(f"{domain}: {name} needs a completion observation")
        sequence.append(dict(name=name, subtask_type=name, when=when))
        subtasks[name] = dict(
            goal_template=step["goal"],
            base_actions=[dict(tool=tool, when="always")] if tool else [],
            executor_sys_rules=step["rules"],
            parse_rules=step["parse"],
            done_when_all=[done],
            patch_ops_policy={"allowed": [dict(op="set", path="task_state." + f) for f in step["writes"]]},
        )
    family = {key: ir[key] for key in ("identity_field", "identity_prompt", "identity_label", "init_rules")}
    family.update(opening_fields=[ir["identity_field"]], goal_template=f"Resolve the customer's {domain} request",
                  task_state_schema={"fields": fields}, success_when_all=["task_state.resolved == true"],
                  agent_prompts=dict(instruct_system="Ask the customer for the information or confirmation specified by this step. Use the known details.",
                                     executor_system="Call the designated tool using the observed state and the instructions for this step."),
                  base_subtask_sequence=sequence)
    return {"task_spec": {domain: family}, "subtask_spec": subtasks}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain", choices=["airline", "retail"])
    parser.add_argument("--generate", action="store_true", help="request fresh IR via the Responses API")
    parser.add_argument("--sources", nargs="+", choices=SOURCES, default=SOURCES)
    parser.add_argument("--model", default="gpt-6.2-sol")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    workspace = args.workspace or HERE / "inputs" / args.domain
    ir_path = workspace / "workflow_ir.json"
    data = inputs(args.domain)
    if args.generate:
        from openai import OpenAI

        selected = {name: data[name] for name in args.sources}
        prompt = CONTRACT + "\n" + json.dumps(selected, ensure_ascii=False)
        client = OpenAI(base_url=os.environ["SCHEMAGEN_BASE_URL"], api_key=os.environ["SCHEMAGEN_API_KEY"], timeout=600, max_retries=0)
        with client.responses.stream(model=args.model, input=prompt, store=False) as stream:
            response = stream.get_final_response()
        raw = response.output_text.strip().removeprefix("```json").removesuffix("```").strip()
        ir = json.loads(raw)
        compile_ir(args.domain, ir, data["tools"])
        write(ir_path, ir)
        write(workspace / "provenance.json", dict(model=response.model, sources=args.sources,
             prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest()))
    ir = json.loads(ir_path.read_text())
    out = args.out or ROOT / "code/schemas" / (args.domain + "_compiled")
    for name, artifact in compile_ir(args.domain, ir, data["tools"]).items():
        write(out / (name + ".json"), artifact)


if __name__ == "__main__":
    main()
