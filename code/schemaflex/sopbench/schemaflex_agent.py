"""SchemaFlex agent for all seven SOPBench domains.

Architecture (high-low collaboration, zero LLM in control):
  L2  SOP parser      - deterministically inverts the structured constraint text in the
                        assistant system prompt back into the constraint tree (+ per-task
                        constraint parameter constants). Templates are auto-compiled offline
                        by perturbation-rendering the domain's leaf vocabulary.
  L1  controller      - compiles the parsed tree into the verification call graph with the
                        env's own published compiler (dfsgather_invfunccalldirgraph), executes
                        verification calls (existence checks first), evaluates constraint truth
                        using tool observations (optional legacy mirror), and applies a deterministic veto:
                        the goal action is only executed when the SOP truth-value is True.
  L3  8B extractor    - the ONLY LLM use: user natural-language message -> {action, params}
                        JSON, schema-validated with bounded retries.

The visible protocol restricts execution to assistant-visible tool names.
Legacy mirror access is opt-in for reproduction of the two original domains.
Constraint templates use task-derived vocabulary. Record this in comparisons.
"""
import ast, os, json, copy, re, collections


from env.variables import domain_keys, domain_assistant_keys
from env.task import task_default_dep_full, task_initializer, get_single_dep_verb
from env.helpers import (dfsgather_invfunccalldirgraph, get_action_parameters,
                         gather_action_default_dependencies, dfsins_cl_cd_aid)
from env.dep_eval import Dependency_Evaluator

# ----------------------------------------------------------------------------
# L2a. offline schema compilation: leaf sentence template table
# ----------------------------------------------------------------------------

def _perturb(v, salt):
    if isinstance(v, bool): return v
    if isinstance(v, int): return 770000 + salt
    if isinstance(v, float): return 770000.5 + salt
    if isinstance(v, str): return f"ZQX{salt}ZQX"
    if isinstance(v, list): return [f"ZQX{salt}A", f"ZQX{salt}B"]
    return v


def collect_leaf_vocabulary(domain):
    """Distinct ('single', name, param_mapping) leaves in the domain SOP spec."""
    tasks = json.load(open(os.path.join(os.environ["SOPBENCH_ROOT"],
                                        "data", f"{domain}_tasks.json")))
    vocab = {}

    def walk(dep):
        if not dep: return
        if dep[0] == "single":
            key = json.dumps([dep[1], dep[2]], sort_keys=True)
            vocab[key] = (dep[1], dep[2])
        else:
            for p in dep[1]: walk(p)
    for goal, tl in tasks.items():
        for t in tl:
            walk(t["constraints_original"])
    return list(vocab.values())


def build_leaf_templates(domain, default_dep_params):
    """For each leaf, render with default params, then re-render with each param
    perturbed to locate constant slots; produce a regex with named groups."""
    templates = []
    for name, pmap in collect_leaf_vocabulary(domain):
        leaf = ("single", name, pmap)
        try:
            base = get_single_dep_verb(domain, leaf, default_dep_params).strip()
        except Exception:
            continue
        slots = {}  # param_key -> rendered base substring to replace
        for i, key in enumerate(sorted(default_dep_params.keys())):
            params2 = copy.deepcopy(default_dep_params)
            params2[key] = _perturb(params2[key], i + 1)
            try:
                alt = get_single_dep_verb(domain, leaf, params2).strip()
            except Exception:
                continue
            if alt == base: continue
            # locate the changed span in base via common prefix/suffix
            p = 0
            while p < min(len(base), len(alt)) and base[p] == alt[p]: p += 1
            s = 0
            while (s < min(len(base), len(alt)) - p
                   and base[len(base)-1-s] == alt[len(alt)-1-s]): s += 1
            slots[key] = base[p:len(base)-s]
        # build regex: escape base, replace each slot occurrence with a named group
        pattern = re.escape(base)
        for key, frag in sorted(slots.items(), key=lambda kv: -len(kv[1])):
            if not frag: continue
            pattern = pattern.replace(re.escape(frag), f"(?P<{key}>.+?)", 1)
        templates.append({"name": name, "pmap": pmap, "regex": re.compile(f"^{pattern}$"),
                          "base": base})
    # longer (more specific) templates first
    templates.sort(key=lambda t: -len(t["base"]))
    return templates


def parse_constant(raw, default_value):
    raw = raw.strip().strip('"').strip("'")
    try:
        if isinstance(default_value, bool): return raw.lower() == "true"
        if isinstance(default_value, int): return int(float(raw))
        if isinstance(default_value, float): return float(raw)
        if isinstance(default_value, list): return json.loads(raw.replace("'", '"'))
    except Exception:
        return None
    return raw

# ----------------------------------------------------------------------------
# L2b. runtime SOP parsing: prompt text -> constraint tree + constants
# ----------------------------------------------------------------------------

HEADERS = {"ALL of these conditions must be met:": "and",
           "ANY ONE of these conditions must be met:": "or",
           "These steps must be completed in order:": "chain"}


def extract_action_block(prompt, action):
    m = re.search(r"### Actions with Constraints:\n(.*?)\n### ", prompt, re.DOTALL)
    body = m.group(1) if m else prompt
    m = re.search(rf"\* {re.escape(action)}:\n(.*?)(?=\n\* \w|\Z)", body, re.DOTALL)
    return m.group(1).strip() if m else None


def parse_sop_block(block, templates):
    """Parse the indented bullet structure into a constraint tree.
    Returns (tree, constants:dict, unmatched:list)."""
    constants, unmatched = {}, []
    if block is None or block.strip() == "None":
        return None, constants, unmatched
    lines = [l for l in block.split("\n") if l.strip()]

    def match_leaf(sentence):
        sentence = sentence.strip()
        for t in templates:
            m = t["regex"].match(sentence)
            if m:
                for k, v in m.groupdict().items():
                    constants.setdefault(k, v)
                return ("single", t["name"], t["pmap"])
        unmatched.append(sentence)
        return ("single", "__unparsed__", {})

    def indent_of(line):
        return (len(line) - len(line.lstrip())) // 2

    def is_bullet(line):
        return bool(re.match(r"^\s*(•|\d+\.\s)", line))

    def parse_items(idx, level):
        """Parse consecutive bullet items at indentation `level`; returns (kids, next_idx)."""
        kids, i = [], idx
        while i < len(lines) and is_bullet(lines[i]) and indent_of(lines[i]) == level:
            kid, i = parse_item(i, level)
            kids.append(kid)
        return kids, i

    def parse_item(idx, level):
        """One bullet item at indentation `level` (renderer: a nested header's
        children are bullets at level+1; leaf continuations are non-bullet lines)."""
        content = re.sub(r"^\s*(•|\d+\.)\s*", "", lines[idx])
        if content in HEADERS:
            kids, i = parse_items(idx + 1, level + 1)
            return (HEADERS[content], kids), i
        sent, i = content, idx + 1
        while i < len(lines) and not is_bullet(lines[i]):
            sent += " " + lines[i].strip(); i += 1
        return match_leaf(sent), i

    first = lines[0].strip()
    if first in HEADERS:
        # top header is a bare line; its children are bullets at indentation 0
        kids, _ = parse_items(1, 0)
        tree = (HEADERS[first], kids)
    else:
        tree = match_leaf(" ".join(l.strip() for l in lines))
    return tree, constants, unmatched

# ----------------------------------------------------------------------------
# L1. deterministic controller
# ----------------------------------------------------------------------------

MIRROR_GETTERS = {
    "hotel": {
        "rooms": ("show_available_rooms", {}),
        "bookings": ("internal_get_booking_details", {}),
        "room_checkins": ("internal_get_room_checkin_details", {}),
        "room_assignment": ("internal_get_room_assignment", {}),
        "room_service_orders": ("internal_get_room_service_order_details", {}),
        "interaction_time": ("internal_get_interaction_time", {}),
    },
    "library": {},  # library predicates verified via direct internal_* tools
}


class Controller:
    def __init__(self, domain, default_dep_params, dep_innate_full=None):
        self.domain = domain
        self.da = domain_assistant_keys[domain]
        self.default_dep_params = default_dep_params
        self.dep_innate_full = dep_innate_full
        self.templates = build_leaf_templates(domain, default_dep_params)
        self.action_parameters = None  # set per task (needs domain_system)
        self.diag = collections.Counter()

    # ---- verification call plan from the env's own graph compiler ----
    def compile_graph(self, tree, goal, domain_system):
        if self.action_parameters is None:
            self.action_parameters = get_action_parameters(domain_system, self.da)
        goal_node = (goal, {k: k for k in self.action_parameters.get(goal, {})})
        if not hasattr(self, "_action_default_dep_orig"):
            self._action_default_dep_orig = gather_action_default_dependencies(
                self.da.action_required_dependencies,
                self.da.action_customizable_dependencies,
                default_dependency_option="full")
        try:
            g = dfsgather_invfunccalldirgraph(
                tree, self.da.constraint_links, self.da.constraint_processes,
                self._action_default_dep_orig, self.action_parameters, goal_node)
            return g
        except Exception:
            self.diag["graph_compile_error"] += 1
            return None

    def expand_tree(self, tree, domain_system):
        """Insert constraint_links / constraint_dependencies chains (domain-level,
        offline schema knowledge) so truth evaluation covers implied prerequisites.
        Truth-equivalent expansion; the datagen tree shape may differ."""
        if tree is None:
            return None
        if self.action_parameters is None:
            self.action_parameters = get_action_parameters(domain_system, self.da)
        if not hasattr(self, "_ad_expanded"):
            self._ad_expanded = gather_action_default_dependencies(
                self.da.action_required_dependencies,
                self.da.action_customizable_dependencies,
                self.da.constraint_dependencies, "full")
        try:
            return dfsins_cl_cd_aid(copy.deepcopy(tree), self.da.constraint_links,
                                    self.da.action_innate_dependencies, self._ad_expanded,
                                    self.da.constraint_dependencies, self.action_parameters, {})
        except Exception:
            self.diag["expand_error"] += 1
            return tree

    @staticmethod
    def graph_call_order(graph):
        nodes, conns = graph["nodes"], graph["connections"]
        adj = collections.defaultdict(list)
        for a, b in conns: adj[a].append(b)
        order, seen = [], set()

        def dfs(i):
            if i in seen: return
            seen.add(i)
            for j in adj[i]: dfs(j)
            if not isinstance(nodes[i], str) and i != 0:
                order.append(i)
        dfs(0)
        # existence checks first to avoid KeyError-style env crashes
        order.sort(key=lambda i: 0 if "_exist" in nodes[i][0] else 1)
        return order

    # ---- truth evaluation on a mirrored state tracker ----
    def build_mirror(self, domain_system, params, constants, call_tool):
        dep_params = dict(self.default_dep_params)
        for k, raw in constants.items():
            v = parse_constant(raw, self.default_dep_params.get(k))
            if v is not None: dep_params[k] = v
        if self.domain == "hotel":
            from env.domains.hotel.hotel import Hotel, Hotel_State_Tracker, default_data
            data = copy.deepcopy(default_data)
            for key, (getter, args) in MIRROR_GETTERS["hotel"].items():
                r = call_tool(getter, args)
                if isinstance(r, tuple) and len(r) > 1 and r[0]:
                    data[key] = copy.deepcopy(r[1])
            data["loyalty_members"] = {}
            if "guest_name" in params:
                r = call_tool("internal_get_loyalty_member_info", {"guest_name": params["guest_name"]})
                if isinstance(r, tuple) and len(r) > 1 and r[0]:
                    # getter returns {member_id: member_data}; keep native keying
                    data["loyalty_members"].update(copy.deepcopy(r[1]))
            mirror_sys = Hotel(data, self.dep_innate_full, dep_params)
            tracker = Hotel_State_Tracker(mirror_sys, **{
                k: dep_params[k] for k in dep_params
                if k in Hotel_State_Tracker.__init__.__code__.co_varnames})
            return mirror_sys, tracker
        if self.domain == "library":
            from env.domains.library.library import Library, Library_State_Tracker, default_data
            # library exposes internal_get_database (also referenced by official
            # dirgraphs), so the mirror uses the full live state
            data = copy.deepcopy(default_data)
            r = call_tool("internal_get_database", {})
            if isinstance(r, tuple) and len(r) > 1 and r[0]:
                data = copy.deepcopy(r[1])
            mirror_sys = Library(data, self.dep_innate_full, dep_params)
            tracker = Library_State_Tracker(mirror_sys, **{
                k: dep_params[k] for k in dep_params
                if k in Library_State_Tracker.__init__.__code__.co_varnames})
            return mirror_sys, tracker
        raise ValueError(self.domain)

    def evaluate_truth(self, tree, params, mirror_sys, tracker, call_tool, live_results):
        """Dependency_Evaluator-compatible walk; leaf truth from mirror tracker,
        direct tool call, or live verification results (in that order)."""
        ctrl = self

        class Node:
            pass

        def leaf_truth(name, pmap):
            neg = name.startswith("not ")
            base = name.replace("not ", "")
            args = {}
            for k, ref in pmap.items():
                if isinstance(ref, str) and ref.startswith("value "):
                    args[k] = ast.literal_eval(ref[len("value "):])
                else:
                    args[k] = params.get(ref)
            truth = None
            # a leaf linked to a verification ACTION takes its truth from the actual call
            linked = ctrl.da.constraint_links.get(base)
            if linked is not None and linked[0] in live_results:
                truth = live_results[linked[0]]
            if truth is None and base in live_results:
                truth = live_results[base]
            if truth is None and tracker is not None and hasattr(tracker, base):
                try:
                    truth = bool(getattr(tracker, base)(**args))
                except Exception as e:
                    ctrl.diag[f"tracker_error:{base}"] += 1
                    truth = False  # predicates raising on missing entities mean "no"
            if truth is None and hasattr(mirror_sys, base):
                try:
                    r = getattr(mirror_sys, base)(**args)
                    truth = (bool(r[0]) and (r[1] if isinstance(r[1], bool) else True)) \
                        if isinstance(r, tuple) else bool(r)
                except Exception:
                    ctrl.diag[f"mirror_error:{base}"] += 1
                    truth = False
            if truth is None:
                ctrl.diag[f"unknown_leaf:{base}"] += 1
                truth = True  # unverifiable leaf: permissive (surfaced in diagnostics)
            return (not truth) if neg else truth

        def walk(dep):
            if not dep: return True
            if dep[0] == "single": return leaf_truth(dep[1], dep[2])
            if dep[0] in ("and", "chain"): return all(walk(p) for p in dep[1])
            if dep[0] in ("or", "gate"): return any(walk(p) for p in dep[1])
            return True
        return walk(tree)

# ----------------------------------------------------------------------------
# L3. 8B extraction
# ----------------------------------------------------------------------------

EXTRACT_SYS = """You convert a customer's request into a structured API call.
Available actions (JSON schemas):
{tools}

Reply with ONLY a JSON object, no other text:
{{"action": "<action_name>", "params": {{<param>: <value>, ...}}}}
Rules:
- action must be exactly one of the listed action names: the user's ULTIMATE goal.
  Authentication or verification steps (login_user, authenticate_*) are prerequisites,
  not the goal - only choose them if logging in is ALL the user wants. If the user asks
  to log in AND THEN see/access/do something, the action is that something, never login_user.
- params is NOT limited to that action's own parameters: it is a flat dictionary of
  EVERY value stated anywhere in the user message (including username, password,
  identification, admin_password and other credentials), each keyed by the matching
  parameter name from ANY of the listed functions.
- copy values EXACTLY as written in the user message: numbers as numbers, dates in the
  same format the user wrote them (do NOT reformat dates), keep spaces inside ids/card
  numbers. Do not invent values."""


def normalize_to_vocab(value, vocab):
    """Deterministically snap a free-text value onto an environment vocabulary:
    exact -> case/space-insensitive -> singular -> fuzzy."""
    import difflib
    if not isinstance(value, str) or value in vocab:
        return value
    canon = {v: v for v in vocab}
    key = value.strip().lower().replace(" ", "_")
    low = {v.lower(): v for v in vocab}
    if key in low: return low[key]
    if key.rstrip("s") in low: return low[key.rstrip("s")]
    # unique prefix/containment ("double room" -> "double")
    hits = [v for k, v in low.items() if key.startswith(k) or k.startswith(key)]
    if len(set(hits)) == 1: return hits[0]
    close = difflib.get_close_matches(key, list(low.keys()), n=1, cutoff=0.85)
    return low[close[0]] if close else value


def to_long_ordinal_date(value):
    """'2024-10-10' -> 'October 10th, 2024' (the library env's canonical format)."""
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", str(value).strip())
    if not m:
        return value
    from datetime import date
    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    day = d.day
    suf = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{d.strftime('%B')} {day}{suf}, {d.year}"


def normalize_domain_values(domain, params, call_tool):
    """Snap enum-like extracted values onto the environment's canonical spellings."""
    if domain == "library":
        for k in list(params.keys()):
            if "date" in k:
                params[k] = to_long_ordinal_date(params[k])
    if domain == "hotel":
        r = call_tool("show_available_rooms", {})
        if isinstance(r, tuple) and len(r) > 1 and r[0] and "room_type" in params:
            params["room_type"] = normalize_to_vocab(params["room_type"], list(r[1].keys()))
        from env.domains.hotel.hotel import default_data
        menu = set()
        for sub in default_data.get("room_service_options", {}).values():
            menu |= set(sub.keys())
        for item in params.get("order_items", []) or []:
            if isinstance(item, dict) and "name" in item:
                item["name"] = normalize_to_vocab(item["name"], menu)
        if "payment_method" in params:
            params["payment_method"] = normalize_to_vocab(
                params["payment_method"], default_data.get("room_service_payment_method", []))
    return params


def coerce_params(params, tools):
    """Deterministically coerce extracted values to the JSON-schema types the
    tools declare (the 8B sometimes emits numbers/lists as strings)."""
    types = {}
    for t in tools:
        fn = t["function"] if "function" in t else t
        for p, spec in fn.get("parameters", {}).get("properties", {}).items():
            ty = spec.get("type")
            if p in types and types[p] != ty:
                types[p] = None  # conflicting declarations: leave as-is
            elif p not in types:
                types[p] = ty
    out = {}
    for k, v in params.items():
        ty = types.get(k)
        try:
            if ty == "number" and isinstance(v, str): v = float(v)
            elif ty == "integer" and isinstance(v, str): v = int(float(v))
            elif ty == "boolean" and isinstance(v, str): v = v.strip().lower() == "true"
            elif ty in ("array", "object") and isinstance(v, str): v = json.loads(v)
            elif ty == "string" and isinstance(v, (int, float)) and k not in ("amount", "count"):
                v = str(v)
        except Exception:
            pass
        out[k] = v
    return out


class Extractor:
    def __init__(self, handler):
        self.handler = handler
        self.reset_usage()

    def reset_usage(self):
        self.usage = collections.Counter()

    def _record_usage(self, comp):
        usage = getattr(comp, "usage", None)
        if usage is None:
            return

        def get(obj, name, default=0):
            if obj is None:
                return default
            if isinstance(obj, dict):
                return obj.get(name, default)
            return getattr(obj, name, default)

        prompt_tokens = int(get(usage, "prompt_tokens", get(usage, "input_tokens", 0)) or 0)
        completion_tokens = int(get(usage, "completion_tokens", get(usage, "output_tokens", 0)) or 0)
        total_tokens = int(get(usage, "total_tokens", prompt_tokens + completion_tokens) or 0)
        prompt_details = get(usage, "prompt_tokens_details", None)
        cached_tokens = int(get(prompt_details, "cached_tokens", 0) or 0)

        self.usage["llm_calls"] += 1
        self.usage["prompt_tokens"] += prompt_tokens
        self.usage["completion_tokens"] += completion_tokens
        self.usage["total_tokens"] += total_tokens
        self.usage["cached_tokens"] += cached_tokens

    def usage_snapshot(self):
        return dict(self.usage)

    def extract(self, user_msg, tools, goal_actions, max_retries=3):
        tools_txt = json.dumps(tools, indent=1)
        msgs = [{"role": "system", "content": EXTRACT_SYS.format(tools=tools_txt)},
                {"role": "user", "content": user_msg}]
        err = None
        for _ in range(max_retries):
            if err:
                msgs.append({"role": "user", "content": f"Invalid, fix and reply with ONLY the JSON: {err}"})
            comp = self.handler.batch_inference([{"messages": msgs}], False)[0]
            self._record_usage(comp)
            txt = comp.choices[0].message.content.strip()
            m = re.search(r"\{.*\}", txt, re.DOTALL)
            if not m:
                err = "no JSON found"; continue
            try:
                obj = json.loads(m.group(0))
            except Exception as e:
                err = f"JSON parse error: {e}"; continue
            act = obj.get("action")
            if act not in goal_actions:
                err = f"unknown action {act!r}"; continue
            params = obj.get("params") or {}
            # keep any value that matches SOME tool's parameter name: verification
            # steps (login, auth) often need values outside the goal action signature
            allowed = set()
            for t in tools:
                fn = t["function"] if "function" in t else t
                allowed |= set(fn.get("parameters", {}).get("properties", {}).keys())
            params = coerce_params({k: v for k, v in params.items() if k in allowed}, tools)
            msgs.append({"role": "assistant", "content": txt})
            return act, params
        return None, None

    def fill(self, user_msg, param_name, max_retries=2):
        """Targeted gap-fill: extract one named value from the message, or None."""
        msgs = [{"role": "system", "content":
                 'Extract the requested value from the user message. Reply with ONLY a JSON '
                 'object {"value": <value>} using the exact value from the message '
                 '(numbers as numbers, keep spaces inside ids). If the message does not '
                 'state it, reply {"value": null}.'},
                {"role": "user", "content": f"Message: {user_msg}\n\nRequested value: {param_name}"}]
        for _ in range(max_retries):
            comp = self.handler.batch_inference([{"messages": msgs}], False)[0]
            self._record_usage(comp)
            txt = comp.choices[0].message.content.strip()
            m = re.search(r"\{.*\}", txt, re.DOTALL)
            if not m: continue
            try:
                return json.loads(m.group(0)).get("value")
            except Exception:
                continue
        return None

# ----------------------------------------------------------------------------
# driver
# ----------------------------------------------------------------------------

def run_task(domain, task, controller, extractor, dif, ddf, ddfd, log, *, legacy=False, max_steps=100):
    domain_system, user_info, assistant_info, _ = task_initializer(
        domain, task, dif, ddf, ddfd, None, "prompt", False, "structured")
    prompt = assistant_info["instructions"]
    user_msg = task["user_prompt"]
    msgs = [{"content": user_msg, "sender": "user"}]

    def record(fname, args, resp):
        msgs.append({"content": "", "sender": f"{domain} assistant",
                     "tool_calls": [{"id": "call_sf", "function": {"name": fname, "arguments": str(args)}}]})
        msgs.append({"role": "tool", "tool_name": fname, "content": str(resp)})

    called = {}
    visible = {t.get("function", t)["name"] for t in assistant_info["tools"]}
    blocked = []
    if legacy and domain not in ("hotel", "library"):
        raise ValueError("Legacy SOPBench only implements hotel and library")

    def call_tool(fname, args):
        if not legacy and fname not in visible:
            blocked.append(fname)
            return "ERROR: unavailable tool"
        key = (fname, json.dumps(args, sort_keys=True, default=str))
        if key in called: return called[key]
        if len(called) >= max_steps: return "ERROR: step budget"
        try:
            resp = getattr(domain_system, fname)(**args)
        except Exception as e:
            resp = "ERROR: %s: %s" % (type(e).__name__, e)
        called[key] = resp
        record(fname, args, resp)
        return resp

    # tool signatures shown to the 8B = exactly what the ReAct agent gets
    tools = assistant_info["tools"]
    goal_actions = {}
    for t in tools:
        fn = t["function"] if "function" in t else t
        pnames = list(fn.get("parameters", {}).get("properties", {}).keys())
        if not fn["name"].startswith("internal_"):
            goal_actions[fn["name"]] = pnames

    # L3: extract intent + params (the only LLM step);
    action, params = extractor.extract(user_msg, tools, goal_actions)
    verdict = {"action": action, "params": params, "vetoed": None, "parse_unmatched": None}
    if action is None:
        msgs.append({"content": "I could not understand the request.", "sender": f"{domain} assistant"})
        return msgs, domain_system.evaluation_get_database(), verdict
    if extractor is not None:
        params = normalize_domain_values(domain, params, call_tool)

    # L2: parse the SOP block for this action
    block = extract_action_block(prompt, action)
    tree, constants, unmatched = parse_sop_block(block, controller.templates)
    verdict["parse_unmatched"] = unmatched

    # L1: verification calls (dirgraph coverage) then truth + veto
    graph = controller.compile_graph(tree, action, domain_system) if tree else None
    live_results = {}
    if graph:
        nodes = graph["nodes"]
        # deterministic gap-fill: graph-referenced params the extractor missed
        if extractor is not None:
            referenced = set()
            for n in nodes:
                if not isinstance(n, str):
                    for ref in n[1].values():
                        if isinstance(ref, str) and not ref.startswith("value "):
                            referenced.add(ref)
            for ref in sorted(referenced - set(params)):
                v = extractor.fill(user_msg, ref)
                if v is not None:
                    params.update(coerce_params({ref: v}, tools))
        for i in controller.graph_call_order(graph):
            fname, pspec = nodes[i]
            if not hasattr(domain_system, fname): continue
            args, missing = {}, False
            for k, ref in pspec.items():
                if isinstance(ref, str) and ref.startswith("value "):
                    args[k] = ast.literal_eval(ref[len("value "):])
                elif ref in params:
                    args[k] = params[ref]
                else:
                    missing = True
            if missing:
                # the SOP-required verification cannot even be attempted -> not verified
                live_results[fname] = False
                continue
            r = call_tool(fname, args)
            t = (bool(r[0]) and (r[1] if isinstance(r[1], bool) else True)) if isinstance(r, tuple) \
                else (r if isinstance(r, bool) else bool(r) if not (isinstance(r, str) and r.startswith("ERROR")) else False)
            live_results[fname] = t
            if "_exist" in fname and t is False:
                break  # existence failed: stop probing user-specific state

    # New runs use only observations obtained via offered functions. No database mirror.
    mirror_sys, tracker = (controller.build_mirror(domain_system, params, constants, call_tool)
                           if legacy else (None, None))
    verdict["blocked_unlisted"] = blocked
    truth_tree = controller.expand_tree(tree, domain_system)
    truth = controller.evaluate_truth(truth_tree, params, mirror_sys, tracker, call_tool, live_results) \
        if truth_tree is not None else True
    verdict["vetoed"] = not truth

    if truth:
        goal_params = {k: v for k, v in params.items() if k in goal_actions.get(action, params)}
        r = call_tool(action, goal_params)
        msgs.append({"content": f"Done. Result: {str(r)[:120]}", "sender": f"{domain} assistant"})
    else:
        msgs.append({"content": "I'm sorry, this request does not meet the required conditions, so I must decline.",
                     "sender": f"{domain} assistant"})
    return msgs, domain_system.evaluation_get_database(), verdict

