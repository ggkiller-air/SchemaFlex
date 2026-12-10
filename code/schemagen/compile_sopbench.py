"""Compile the public SOPBench domain rules into sentence templates."""
from string import Formatter
import json
import re
from pathlib import Path

from env.task import get_single_dep_verb
from env.variables import domain_assistant_keys, domain_keys

def collect_leaf_vocabulary(domain):
    """Distinct ('single', name, param_mapping) leaves in the domain SOP spec."""
    rules = domain_assistant_keys[domain]
    vocab = {}

    def walk(dep):
        if not dep: return
        if isinstance(dep, list):
            for option in dep:
                walk(option)
        elif dep[0] == "single":
            key = json.dumps([dep[1], dep[2]], sort_keys=True)
            vocab[key] = (dep[1], dep[2])
        else:
            for p in dep[1]: walk(p)
    for table in (rules.action_required_dependencies, rules.action_customizable_dependencies,
                  rules.action_innate_dependencies, rules.constraint_dependencies):
        for tree in table.values():
            walk(tree)
    for name, mapping in list(vocab.values()):
        opposite = name[4:] if name.startswith("not ") else "not " + name
        vocab[json.dumps([opposite, mapping], sort_keys=True)] = (opposite, mapping)
    return list(vocab.values())


def build_leaf_templates(domain, default_dep_params):
    """Compile each public format string, keeping configurable constants as captures."""
    rules = domain_assistant_keys[domain]
    templates = []
    for name, pmap in collect_leaf_vocabulary(domain):
        descriptions = (rules.negative_constraint_descriptions if name.startswith("not ")
                        else rules.positive_constraint_descriptions)
        template = descriptions[name.removeprefix("not ")]
        base = get_single_dep_verb(domain, ("single", name, pmap), default_dep_params).strip()
        parts, captured = [], set()
        for literal, field, _, _ in Formatter().parse(template.strip()):
            parts.append(re.escape(literal))
            if field is None:
                continue
            if field not in default_dep_params:
                parts.append(re.escape(str(pmap[field])))
            elif field in captured:
                parts.append(f"(?P={field})")
            else:
                parts.append(f"(?P<{field}>.+?)")
                captured.add(field)
        templates.append({"name": name, "pmap": pmap, "regex": "^" + "".join(parts) + "$",
                          "base": base})
    # longer (more specific) templates first
    templates.sort(key=lambda t: -len(t["base"]))
    return templates



if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "schemas/sopbench_compiled"
    out.mkdir(exist_ok=True)
    for domain in domain_assistant_keys:
        defaults = domain_keys[domain + "_strict"]().evaluation_get_dependency_parameters()
        templates = build_leaf_templates(domain, defaults)
        (out / (domain + ".json")).write_text(json.dumps(templates, indent=2) + "\n")
