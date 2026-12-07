"""MySLMAgent — schema-driven SLM agent for ToolSandbox.

Ports the SLM+schema mode of tau2-bench's ``SchemaSoloAgent``
(``code/schemaflex/tau2/schema_agent.py``) onto ToolSandbox's message-routing
role interface (``BaseRole``). The small model runs in three roles per episode:

* **MacroStateInitializer** (one call): read the ticket + the family's
  ``init_rules`` / ``task_state_schema`` and emit the initial ``task_state``.
* **Executor** (one call per step): pick ONE tool call for the active subtask.
  The local vLLM server has no tool-call parser, so the executor is prompted to
  emit ``{"tool_name": ..., "arguments": {...}}`` JSON, which is parsed and
  converted into ToolSandbox's canonical tool-call format (python code addressed
  to the EXECUTION_ENVIRONMENT via ``openai_tool_call_to_python_code``).
* **StateUpdater** (one call per tool result): read the tool result + the
  subtask's ``parse_rules`` and emit ``patch_ops`` over ``task_state``. Python
  validates every op against the subtask's allow-list before applying.

Python keeps only the generic control layer: it walks the family's
``base_subtask_sequence`` and evaluates ``when`` / ``done_when_all`` with a tiny
predicate DSL (no task logic in Python). The final ``RESPOND`` subtask produces
the natural-language answer to the user.

Schema artifact = ``code/schemas/toolsandbox/{task_spec.json, subtask_spec.json}``
(override the dir with ``SCHEMAFLEX_TS_SPEC_DIR``). Families are keyed by
scenario name; the eval entry point sets ``agent.scenario_name`` before play.

SLM endpoint (local vLLM, OpenAI-compatible):
  SLM_BASE_URL   default http://localhost:9000/v1
  SLM_MODEL_NAME default qwen3-8b
  SLM_API_KEY    default EMPTY
"""

from __future__ import annotations

import json
import os
import re
import uuid
from collections import defaultdict
from logging import getLogger
from pathlib import Path
from typing import Any, Optional

import httpx
from openai import OpenAI
from openai.types.chat.chat_completion_message_tool_call import (
    ChatCompletionMessageToolCall,
    Function,
)
from tenacity import retry, stop_after_attempt, wait_random_exponential

from tool_sandbox.common.execution_context import RoleType, get_current_context
from tool_sandbox.common.message_conversion import (
    Message,
    openai_tool_call_to_python_code,
)
from tool_sandbox.common.tool_conversion import convert_to_openai_tool
from tool_sandbox.roles.base_role import BaseRole

LOGGER = getLogger(__name__)


# --------------------------------------------------------------------------- #
# Prefix-cache measurement for vLLM servers that don't report cached_tokens in
# usage. The Prometheus /metrics endpoint exposes block-level counters
# (vllm:gpu_prefix_cache_{queries,hits}_total, block_size in cache_config_info);
# sampling them around a single sequential request gives that request's cached
# token count as hits_delta * block_size. Only valid when the eval is the sole
# client during the call window — a queries_delta that doesn't roughly match
# the request's prompt_tokens means concurrent traffic, and the sample is
# discarded.
# --------------------------------------------------------------------------- #

_METRICS_URL_STATUS: dict[str, Optional[str]] = {}  # base_url -> metrics URL | None


def _metrics_url(base_url: str) -> Optional[str]:
    if base_url in _METRICS_URL_STATUS:
        return _METRICS_URL_STATUS[base_url]
    url = base_url.split("/v1")[0].rstrip("/") + "/metrics"
    try:
        httpx.get(url, timeout=2).raise_for_status()
        _METRICS_URL_STATUS[base_url] = url
    except Exception:
        _METRICS_URL_STATUS[base_url] = None
    return _METRICS_URL_STATUS[base_url]


def _prefix_cache_sample(base_url: str) -> Optional[tuple[float, float, int]]:
    """Return (queries_blocks, hits_blocks, block_size) or None."""
    url = _metrics_url(base_url)
    if url is None:
        return None
    try:
        text = httpx.get(url, timeout=2).text
    except Exception:
        return None
    queries = hits = None
    block = 16
    for line in text.splitlines():
        if line.startswith("vllm:gpu_prefix_cache_queries_total"):
            queries = float(line.rsplit(" ", 1)[1])
        elif line.startswith("vllm:gpu_prefix_cache_hits_total"):
            hits = float(line.rsplit(" ", 1)[1])
        elif line.startswith("vllm:cache_config_info"):
            m = re.search(r'block_size="(\d+)"', line)
            if m:
                block = int(m.group(1))
    if queries is None or hits is None:
        return None
    return queries, hits, block


def measure_cached_tokens(
    before: Optional[tuple[float, float, int]],
    after: Optional[tuple[float, float, int]],
    prompt_tokens: int,
) -> Optional[int]:
    """Cached tokens for the request bracketed by the two samples, or None."""
    if before is None or after is None or prompt_tokens <= 0:
        return None
    queries_delta = (after[0] - before[0]) * after[2]
    hits_delta = (after[1] - before[1]) * after[2]
    # Reliability: the queried blocks must roughly cover this prompt and only
    # this prompt; a big mismatch means another client hit the server too.
    if not (0.5 * prompt_tokens <= queries_delta <= 1.5 * prompt_tokens + 64):
        return None
    return max(0, min(int(hits_delta), prompt_tokens))


def make_local_client(base_url: str, api_key: str = "EMPTY") -> OpenAI:
    """OpenAI client for the local vLLM server.

    Passes an explicit httpx client: the env's openai 1.17 still forwards the
    `proxies` kwarg, which httpx 0.28 removed.
    """
    return OpenAI(base_url=base_url, api_key=api_key, http_client=httpx.Client())

# How many times to re-ask the model when it returns unparseable JSON.
_JSON_RETRIES = 2
# Executor attempts per subtask before the templated fallback call is used.
_MAX_SUBTASK_ATTEMPTS = 3

_DEFAULT_SPEC_DIR = Path(__file__).resolve().parents[2] / "schemas" / "toolsandbox"

# --------------------------------------------------------------------------- #
# Per-episode token ledger (read by eval_my_slm.py)
# --------------------------------------------------------------------------- #
# fresh_input excludes cached_tokens; cached_input is usage.prompt_tokens_details
# .cached_tokens when the server reports it (vLLM needs --enable-prompt-tokens-
# details), else 0.
TOKEN_LEDGER: dict[str, dict[str, Any]] = defaultdict(
    lambda: {"fresh_input": 0, "cached_input": 0, "output": 0, "calls": 0, "by_role": {}}
)


def _record_usage(episode: str, role: str, response: Any) -> None:
    usage = getattr(response, "usage", None)
    if usage is None:
        return
    prompt = getattr(usage, "prompt_tokens", 0) or 0
    completion = getattr(usage, "completion_tokens", 0) or 0
    details = getattr(usage, "prompt_tokens_details", None)
    # openai<=1.17 predates prompt caching: the field lands in pydantic's extras
    # as a plain dict instead of a typed object.
    if isinstance(details, dict):
        cached = details.get("cached_tokens", 0) or 0
    else:
        cached = (getattr(details, "cached_tokens", 0) or 0) if details is not None else 0
    # vLLM doesn't put cached_tokens in usage; the caller may have measured it
    # from the server's prefix-cache metrics instead (see _prefix_cache_sample).
    measured = getattr(response, "_sf_cached_tokens", None)
    if not cached and measured is not None:
        cached = min(int(measured), prompt)
    rec = TOKEN_LEDGER[episode]
    rec["fresh_input"] += prompt - cached
    rec["cached_input"] += cached
    rec["output"] += completion
    rec["calls"] += 1
    by_role = rec["by_role"].setdefault(role, {"input": 0, "output": 0, "calls": 0})
    by_role["input"] += prompt
    by_role["output"] += completion
    by_role["calls"] += 1


# --------------------------------------------------------------------------- #
# Spec loading
# --------------------------------------------------------------------------- #


def _strip_meta(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_meta(v)
            for k, v in obj.items()
            if not (k.startswith("__") and k.endswith("__"))
        }
    if isinstance(obj, list):
        return [_strip_meta(v) for v in obj]
    return obj


def load_specs() -> tuple[dict, dict]:
    spec_dir = Path(os.environ.get("SCHEMAFLEX_TS_SPEC_DIR", _DEFAULT_SPEC_DIR))
    task_spec = _strip_meta(json.loads((spec_dir / "task_spec.json").read_text()))
    subtask_spec = _strip_meta(json.loads((spec_dir / "subtask_spec.json").read_text()))
    return task_spec, subtask_spec


# --------------------------------------------------------------------------- #
# Predicate DSL (when / done_when_all) — safe, NOT eval()
# --------------------------------------------------------------------------- #


def _literal(tok: str) -> Any:
    tok = tok.strip()
    if tok == "true":
        return True
    if tok == "false":
        return False
    if tok == "null":
        return None
    if tok == "[]":
        return []
    if len(tok) >= 2 and tok[0] in ("'", '"') and tok[-1] == tok[0]:
        return tok[1:-1]
    try:
        return int(tok)
    except ValueError:
        pass
    try:
        return float(tok)
    except ValueError:
        pass
    return tok


def _field(lhs: str) -> str:
    lhs = lhs.strip()
    return lhs[len("task_state.") :] if lhs.startswith("task_state.") else lhs


def _eval_atom(atom: str, ts: dict) -> bool:
    atom = atom.strip()
    for op in ("==", "!="):
        if op in atom:
            lhs, rhs = atom.split(op, 1)
            lval = ts.get(_field(lhs))
            rval = _literal(rhs)
            # SLMs intermittently store booleans/nulls as quoted strings; normalize
            # the stored side when comparing against a non-string literal.
            if isinstance(lval, str) and not isinstance(rval, str):
                low = lval.strip().lower()
                if low == "true":
                    lval = True
                elif low == "false":
                    lval = False
                elif low in ("null", "none"):
                    lval = None
                elif low == "[]":
                    lval = []
            return (lval == rval) if op == "==" else (lval != rval)
    return bool(ts.get(_field(atom)))


def eval_pred(pred: Any, ts: dict) -> bool:
    if isinstance(pred, list):
        return all(eval_pred(p, ts) for p in pred)
    pred = (pred or "").strip()
    if pred in ("", "always"):
        return True
    if pred == "never":
        return False
    for or_group in pred.split(" or "):
        if all(_eval_atom(a, ts) for a in or_group.split(" and ")):
            return True
    return False


# --------------------------------------------------------------------------- #
# JSON extraction + patch_ops application (control layer)
# --------------------------------------------------------------------------- #

_THINK_RE = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)


def _strip_think(text: str) -> str:
    """Drop Qwen3 <think>...</think> blocks (and an unterminated leading one)."""
    if not text:
        return ""
    text = _THINK_RE.sub("", text)
    if "<think>" in text:  # unterminated (truncated) think block
        text = text.split("<think>")[0]
    return text.strip()


def _extract_json(text: str) -> Optional[dict]:
    """Pull the first balanced ``{...}`` object out of a model response."""
    if not isinstance(text, str):
        return None
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    # Scan balanced braces so trailing prose after the JSON doesn't break parsing.
    start = text.find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if esc:
                esc = False
                continue
            if ch == "\\":
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if in_str:
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[start : i + 1])
                        if isinstance(obj, dict):
                            return obj
                    except Exception:
                        pass
                    break
        start = text.find("{", start + 1)
    return None


def _parse_patch_ops(text: str) -> Optional[list]:
    obj = _extract_json(text)
    if obj is None:
        return None
    ops = obj.get("patch_ops")
    if ops is None and all(k in obj for k in ("op", "path", "value")):
        ops = [obj]
    if isinstance(ops, dict):
        ops = [ops]
    return ops if isinstance(ops, list) else None


def _apply_patch_ops(ts: dict, ops: list, allowed: list) -> list[str]:
    """Apply ``set`` ops, keeping ONLY paths in the allow-list. Returns paths written."""
    allowed_pairs = {
        ("set", _field(str(a.get("path", ""))))
        for a in (allowed or [])
        if isinstance(a, dict) and str(a.get("op")) == "set"
    }
    written = []
    for op in ops if isinstance(ops, list) else []:
        if not isinstance(op, dict) or str(op.get("op")) != "set" or "value" not in op:
            continue
        path = _field(str(op.get("path", "")))
        if ("set", path) not in allowed_pairs:
            continue
        val = op["value"]
        if isinstance(val, str):
            low = val.strip().lower()
            if low == "true":
                val = True
            elif low == "false":
                val = False
            elif low in ("null", "none"):
                val = None
        ts[path] = val
        written.append(path)
    return written


# --------------------------------------------------------------------------- #
# Tool-schema sanitization (flatten anyOf / $ref for SLM-friendly prompts)
# --------------------------------------------------------------------------- #


def _flatten_schema_node(node: Any, defs: dict) -> Any:
    if isinstance(node, list):
        return [_flatten_schema_node(v, defs) for v in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        name = str(node["$ref"]).split("/")[-1]
        return _flatten_schema_node(dict(defs.get(name, {})), defs)
    if "anyOf" in node:
        branches = [_flatten_schema_node(b, defs) for b in node["anyOf"]]
        chosen = next(
            (b for b in branches if isinstance(b, dict) and "enum" in b), None
        ) or branches[0]
        out = dict(chosen)
        if "description" in node and "description" not in out:
            out["description"] = node["description"]
        return {k: v for k, v in out.items() if k != "title"}
    return {
        k: _flatten_schema_node(v, defs)
        for k, v in node.items()
        if k not in ("$defs", "title")
    }


def sanitize_openai_schema(schema: dict) -> dict:
    sch = json.loads(json.dumps(schema))  # deep copy
    fn = sch.get("function")
    if isinstance(fn, dict) and isinstance(fn.get("parameters"), dict):
        params = fn["parameters"]
        defs = params.get("$defs", {})
        fn["parameters"] = _flatten_schema_node(
            {k: v for k, v in params.items() if k != "$defs"}, defs
        )
    return sch


def _resolve_arg_templates(args: dict, ts: dict) -> dict:
    """Resolve ``<task_state.field>`` placeholders in a base_action arg template."""
    resolved = {}
    for key, value in (args or {}).items():
        if isinstance(value, str):
            m = re.fullmatch(r"<task_state\.([A-Za-z0-9_]+)>", value.strip())
            if m:
                resolved[key] = ts.get(m.group(1))
                continue
        resolved[key] = value
    return resolved


# --------------------------------------------------------------------------- #
# Prompts
# --------------------------------------------------------------------------- #

_MACRO_INIT_SYSTEM = """You are the INITIALIZER in a schema-driven personal-assistant loop.
Read the user's request and produce the INITIAL machine-tracked task_state, following the
init rules EXACTLY.

Output a single JSON object and NOTHING else — the task_state with the listed fields.
Hard rules:
- Use ONLY the fields listed below; do not invent fields.
- Use null for any value the request does not state.
- Never infer tool-derived values (timestamps, ids, coordinates) from the request text.
- No markdown, no comments, no prose — JSON object only."""

_MACRO_INIT_USER = """task_state fields (name: type / meaning):
{fields}

Init rules:
{init_rules}

User request:
{ticket}

Return the initial task_state as one JSON object now."""

_EXECUTOR_SYSTEM = """You are the EXECUTOR in a schema-driven control loop for a personal assistant.
You are given ONE subtask, the current machine-tracked task_state, and a RESTRICTED set of tools.
Your only job: emit EXACTLY ONE tool call that advances the current subtask, following its rules.
Do NOT try to solve the whole request; the loop will hand you the next subtask afterwards.

Output a single JSON object and NOTHING else:
{{"tool_name": "<one of the allowed tools>", "arguments": {{...}}}}

Hard rules:
- arguments must be a JSON object matching the tool's parameter schema. Omit optional
  parameters you do not need; NEVER pass null for an omitted parameter.
- Take argument values from task_state, not from your imagination.
- No markdown, no comments, no prose — JSON object only.

User request:
{ticket}"""

_EXECUTOR_USER = """Current subtask: {subtask_name} ({subtask_type})
Goal: {goal}

Rules for this subtask:
{rules}

Allowed tools (JSON schemas):
{tools}

Current task_state (machine-tracked):
{task_state}

{extra}Return the tool call JSON now."""

_STATE_UPDATER_SYSTEM = """You are the STATE_UPDATER in a schema-driven personal-assistant loop.
A tool was just called and returned a result. Read the result and emit patch operations that
update the machine-tracked task_state, following this subtask's parse rules EXACTLY.

Output a single JSON object and NOTHING else:
{{"patch_ops": [ {{"op": "set", "path": "task_state.<field>", "value": <v>}}, ... ]}}

Hard rules:
- Emit a "set" op ONLY for the paths listed under ALLOWED PATHS. Never write any other path.
- If the result gives no new value for a field, omit that field (do not guess, do not fabricate).
- Values must come from the tool result (or the tool call arguments where the rules say so).
- No markdown, no comments, no prose — JSON object only."""

_STATE_UPDATER_USER = """Subtask: {subtask_name} ({subtask_type})

Parse rules:
{parse_rules}

ALLOWED PATHS (you may only 'set' these):
{allowed_paths}

Output format example:
{sys_output_format}

Current task_state:
{task_state}

The tool `{tool_name}` was called with arguments:
{tool_args}

It returned:
{result}

Return the patch_ops JSON now."""

_RESPOND_SYSTEM = """You are a personal assistant finishing a task. All tool work is done; the
machine-tracked task_state below holds the results. Write the final reply to the user.

Hard rules:
- Follow the answer rules EXACTLY, substituting values from task_state.
- One short sentence. No markdown, no JSON, no tool calls, no <think>."""

_RESPOND_USER = """User request:
{ticket}

task_state:
{task_state}

Answer rules:
{respond_rules}

Write the final reply now."""


# --------------------------------------------------------------------------- #
# The agent
# --------------------------------------------------------------------------- #


class MySLMAgent(BaseRole):
    """Schema-driven SLM agent role (see module docstring)."""

    role_type: RoleType = RoleType.AGENT

    def __init__(
        self,
        model_name: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> None:
        self.model_name = model_name or os.environ.get("SLM_MODEL_NAME", "qwen3-8b")
        self.base_url = base_url or os.environ.get("SLM_BASE_URL", "http://localhost:9000/v1")
        self.client = make_local_client(
            base_url=self.base_url,
            api_key=api_key or os.environ.get("SLM_API_KEY", "EMPTY"),
        )
        self.task_spec, self.subtask_spec = load_specs()
        # Set by the eval entry point; selects the task family.
        self.scenario_name: str = ""
        self.reset()

    def reset(self) -> None:
        self.task_state: dict = {}
        self.initialized = False
        self.subtask_done: dict[str, bool] = {}
        self.subtask_attempts: dict[str, int] = defaultdict(int)
        # Pending tool call awaiting its result: {subtask, subtask_type, tool_name, args}
        self.pending: Optional[dict] = None
        self.user_notes: list[str] = []
        self.finished = False

    # -- LLM plumbing ------------------------------------------------------- #

    @retry(wait=wait_random_exponential(multiplier=1, max=20), stop=stop_after_attempt(3))
    def _completion(self, messages: list[dict]) -> Any:
        extra_body = {}
        if "qwen" in self.model_name.lower():
            # Suppress Qwen3's <think> block: pure latency for JSON-only calls.
            extra_body["chat_template_kwargs"] = {"enable_thinking": False}
        before = _prefix_cache_sample(self.base_url)
        response = self.client.chat.completions.create(
            model=self.model_name,
            messages=messages,
            temperature=0.0,
            max_tokens=1024,
            extra_body=extra_body or None,
        )
        if before is not None:
            after = _prefix_cache_sample(self.base_url)
            usage = getattr(response, "usage", None)
            prompt = (getattr(usage, "prompt_tokens", 0) or 0) if usage else 0
            cached = measure_cached_tokens(before, after, prompt)
            if cached is not None:
                object.__setattr__(response, "_sf_cached_tokens", cached)
        return response

    def _chat(self, system: str, user: str, call_name: str) -> str:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        response = self._completion(messages)
        _record_usage(self.scenario_name or "default", call_name, response)
        return _strip_think(response.choices[0].message.content or "")

    def _ask_json(self, system: str, user: str, call_name: str) -> Optional[dict]:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        for _ in range(_JSON_RETRIES + 1):
            response = self._completion(messages)
            _record_usage(self.scenario_name or "default", call_name, response)
            text = _strip_think(response.choices[0].message.content or "")
            obj = _extract_json(text)
            if obj is not None:
                return obj
            messages = messages + [
                {"role": "assistant", "content": text},
                {
                    "role": "user",
                    "content": "That was not valid. Return ONLY a single JSON object, nothing else.",
                },
            ]
        LOGGER.warning("[%s] no valid JSON after %d attempts", call_name, _JSON_RETRIES + 1)
        return None

    # -- family / schema helpers -------------------------------------------- #

    def _family(self) -> dict:
        if getattr(self, 'use_generic', False):
            # This additional family only sees the user and the public tool descriptions.
            self.subtask_spec["VISIBLE_ACTION"] = {
                "goal_template": "Perform the next justified action for the user request.",
                "base_actions": [{"tool": name} for name in self.get_available_tools()],
                "executor_sys_rules": ["Use evidence from prior calls. Do not guess missing required values.",
                                       "Return an empty object if clarification is required."],
                "patch_ops_policy": {"allowed": [
                    {"op": "set", "path": "task_state.evidence"},
                    {"op": "set", "path": "task_state.complete"}]},
                "parse_rules": ["Accumulate relevant output in evidence. Set complete to true only once solved."],
                "sys_output_format": '{"patch_ops":[{"op":"set","path":"task_state.evidence","value":"..."}]}',
                "done_when_all": ["task_state.complete == true"],
            }
            return {"task_state_schema": {"fields": {
                        "request": "user goal", "evidence": "prior tool results or null", "complete": "bool"}},
                    "init_rules": ["Copy the request, set evidence to null and complete to false."],
                    "base_subtask_sequence": [{"name": "visible_action", "subtask_type": "VISIBLE_ACTION",
                                               "when": "always"}, {"name":"answer","subtask_type":"RESPOND"}],
                    "respond_rules": ["Use only observed evidence. Ask for missing information when necessary."]}
        if self.scenario_name in self.task_spec:
            return self.task_spec[self.scenario_name]
        # Fall back to a prefix match so distraction-augmented variants
        # (e.g. <name>_3_distraction_tools) reuse their base family.
        for key in sorted(self.task_spec, key=len, reverse=True):
            if self.scenario_name.startswith(key):
                return self.task_spec[key]
        raise KeyError(
            f"No task family for scenario {self.scenario_name!r} in task_spec.json"
        )

    def _macro_init(self, ticket: str) -> None:
        family = self._family()
        fields = (family.get("task_state_schema", {}) or {}).get("fields", {})
        user = _MACRO_INIT_USER.format(
            fields="\n".join(f"- {k}: {v}" for k, v in fields.items()),
            init_rules="\n".join(f"- {r}" for r in family.get("init_rules", [])),
            ticket=ticket,
        )
        obj = self._ask_json(_MACRO_INIT_SYSTEM, user, call_name="macro_init")
        ts: dict = {}
        if isinstance(obj, dict):
            for k in fields:
                if k in obj:
                    ts[k] = obj[k]
        for k in fields:
            ts.setdefault(k, None)
        ts["resolved"] = False
        self.task_state = ts
        self.initialized = True

    def _active_subtask(self) -> Optional[dict]:
        for st in self._family()["base_subtask_sequence"]:
            if self.subtask_done.get(st["name"]):
                continue
            spec = self.subtask_spec.get(st["subtask_type"], {})
            done_when = spec.get("done_when_all", [])
            if done_when and eval_pred(done_when, self.task_state):
                self.subtask_done[st["name"]] = True
                continue
            if eval_pred(st.get("when", "always"), self.task_state):
                return st
        return None

    def _ticket(self, messages: list[Message]) -> str:
        user_texts = [
            m.content
            for m in messages
            if m.sender == RoleType.USER and m.recipient == RoleType.AGENT
        ]
        return user_texts[0] if user_texts else ""

    # -- executor ------------------------------------------------------------ #

    def _tool_schemas_for(self, subtask_spec: dict) -> tuple[dict[str, Any], str]:
        available_tools = self.get_available_tools()
        wanted = [ba["tool"] for ba in subtask_spec.get("base_actions", [])]
        subset = {n: t for n, t in available_tools.items() if n in wanted}
        schemas = [
            sanitize_openai_schema(convert_to_openai_tool(tool, name))
            for name, tool in subset.items()
        ]
        return subset, json.dumps(schemas, ensure_ascii=False)

    def _executor(self, subtask: dict, ticket: str, last_result: Optional[str]) -> Optional[dict]:
        spec = self.subtask_spec[subtask["subtask_type"]]
        subset, tools_json = self._tool_schemas_for(spec)
        extra = ""
        if last_result:
            extra += f"Last tool result:\n{last_result}\n\n"
        if self.user_notes:
            extra += "Additional user clarifications:\n" + "\n".join(self.user_notes) + "\n\n"
        user = _EXECUTOR_USER.format(
            subtask_name=subtask["name"],
            subtask_type=subtask["subtask_type"],
            goal=spec.get("goal_template", ""),
            rules="\n".join(f"- {r}" for r in spec.get("executor_sys_rules", [])),
            tools=tools_json,
            task_state=json.dumps(self.task_state, ensure_ascii=False),
            extra=extra,
        )
        system = _EXECUTOR_SYSTEM.format(ticket=ticket)
        obj = self._ask_json(system, user, call_name="executor")
        tool_name = None
        arguments: Any = None
        if isinstance(obj, dict):
            tool_name = obj.get("tool_name") or obj.get("name") or obj.get("tool")
            arguments = obj.get("arguments", obj.get("args", {}))
            if isinstance(arguments, str):
                arguments = _extract_json(arguments) or {}
        if tool_name in subset and isinstance(arguments, dict):
            # Drop explicit nulls for optional params: ToolSandbox tools use
            # NOT_GIVEN sentinels and reject None.
            arguments = {k: v for k, v in arguments.items() if v is not None}
            return {"tool_name": tool_name, "arguments": arguments}
        # Deterministic fallback: the schema's templated base action.
        base_actions = [ba for ba in spec.get("base_actions", []) if ba["tool"] in subset]
        if getattr(self, "use_generic", False):
            return None
        if base_actions:
            ba = base_actions[0]
            args = _resolve_arg_templates(ba.get("args", {}), self.task_state)
            args = {k: v for k, v in args.items() if v is not None}
            LOGGER.warning(
                "[executor] %s: unparseable/invalid tool call, using templated fallback %s(%s)",
                subtask["name"], ba["tool"], args,
            )
            return {"tool_name": ba["tool"], "arguments": args}
        return None

    def _tool_call_message(self, tool_name: str, arguments: dict) -> Message:
        """Convert a parsed SLM tool call into ToolSandbox's canonical format."""
        available_tool_names = set(self.get_available_tools().keys())
        tool_call = ChatCompletionMessageToolCall(
            id=f"call_{uuid.uuid4().hex[:16]}",
            type="function",
            function=Function(name=tool_name, arguments=json.dumps(arguments)),
        )
        execution_facing_name = get_current_context().get_execution_facing_tool_name(
            tool_name
        )
        return Message(
            sender=self.role_type,
            recipient=RoleType.EXECUTION_ENVIRONMENT,
            content=openai_tool_call_to_python_code(
                tool_call,
                available_tool_names,
                execution_facing_tool_name=execution_facing_name,
            ),
            openai_tool_call_id=tool_call.id,
            openai_function_name=tool_name,
        )

    # -- state updater -------------------------------------------------------- #

    def _state_update(self, pending: dict, result_text: str) -> None:
        spec = self.subtask_spec.get(pending["subtask_type"], {})
        allowed = (spec.get("patch_ops_policy", {}) or {}).get("allowed", [])
        if not allowed:
            return
        allowed_paths = "\n".join(
            f"- {a['path']}" for a in allowed if isinstance(a, dict) and a.get("op") == "set"
        )
        user = _STATE_UPDATER_USER.format(
            subtask_name=pending["subtask"],
            subtask_type=pending["subtask_type"],
            parse_rules="\n".join(f"- {r}" for r in spec.get("parse_rules", [])),
            allowed_paths=allowed_paths,
            sys_output_format=spec.get("sys_output_format", '{"patch_ops": []}'),
            task_state=json.dumps(self.task_state, ensure_ascii=False),
            tool_name=pending["tool_name"],
            tool_args=json.dumps(pending["arguments"], ensure_ascii=False),
            result=result_text,
        )
        obj = self._ask_json(_STATE_UPDATER_SYSTEM, user, call_name="state_updater")
        ops = None
        if obj is not None:
            ops = obj.get("patch_ops")
            if ops is None and all(k in obj for k in ("op", "path", "value")):
                ops = [obj]
            if isinstance(ops, dict):
                ops = [ops]
        if not isinstance(ops, list):
            LOGGER.warning(
                "[state_updater] %s: no valid patch_ops; task_state unchanged",
                pending["subtask_type"],
            )
            return
        written = _apply_patch_ops(self.task_state, ops, allowed)
        LOGGER.debug(
            "[state_updater] %s wrote %s; task_state=%s",
            pending["subtask_type"],
            written,
            json.dumps(self.task_state, ensure_ascii=False),
        )

    # -- respond (final answer) ------------------------------------------------ #

    def _final_answer(self, ticket: str) -> str:
        family = self._family()
        user = _RESPOND_USER.format(
            ticket=ticket,
            task_state=json.dumps(self.task_state, ensure_ascii=False),
            respond_rules="\n".join(f"- {r}" for r in family.get("respond_rules", [])),
        )
        text = self._chat(_RESPOND_SYSTEM, user, call_name="respond")
        return text or "The task has been completed."

    # -- main loop -------------------------------------------------------------- #

    def respond(self, ending_index: Optional[int] = None) -> None:
        messages = self.get_messages(ending_index=ending_index)
        self.messages_validation(messages=messages)
        messages = self.filter_messages(messages=messages)
        if messages[-1].sender == RoleType.SYSTEM:
            return

        ticket = self._ticket(messages)
        if not self.initialized:
            self._macro_init(ticket)

        last = messages[-1]
        last_result: Optional[str] = None

        # 1) Ingest a tool result -> StateUpdater; check subtask completion.
        if last.sender == RoleType.EXECUTION_ENVIRONMENT and self.pending is not None:
            last_result = last.content or ""
            pending = self.pending
            self.pending = None
            self._state_update(pending, last_result)
            spec = self.subtask_spec.get(pending["subtask_type"], {})
            if eval_pred(spec.get("done_when_all", []), self.task_state):
                self.subtask_done[pending["subtask"]] = True
            elif self.subtask_attempts[pending["subtask"]] >= _MAX_SUBTASK_ATTEMPTS:
                LOGGER.warning(
                    "[control] %s not done after %d attempts; forcing done",
                    pending["subtask"], _MAX_SUBTASK_ATTEMPTS,
                )
                self.subtask_done[pending["subtask"]] = True
        elif last.sender == RoleType.USER and self.initialized and last.content != ticket:
            # Mid-episode user follow-up: keep it as executor/respond context.
            self.user_notes.append(last.content)

        # 2) Walk the schema for the next subtask.
        subtask = self._active_subtask()
        if subtask is None or subtask["subtask_type"] == "RESPOND":
            if subtask is not None:
                self.subtask_done[subtask["name"]] = True
            self.task_state["resolved"] = True
            self.finished = True
            self.add_messages(
                [
                    Message(
                        sender=self.role_type,
                        recipient=RoleType.USER,
                        content=self._final_answer(ticket),
                    )
                ]
            )
            return

        # 3) Executor picks one tool call for the active subtask.
        self.subtask_attempts[subtask["name"]] += 1
        call = self._executor(subtask, ticket, last_result)
        if call is None:
            # Nothing callable (schema error): answer with what we have.
            self.task_state["resolved"] = True
            self.finished = True
            self.add_messages(
                [
                    Message(
                        sender=self.role_type,
                        recipient=RoleType.USER,
                        content=self._final_answer(ticket),
                    )
                ]
            )
            return
        self.pending = {
            "subtask": subtask["name"],
            "subtask_type": subtask["subtask_type"],
            "tool_name": call["tool_name"],
            "arguments": call["arguments"],
        }
        self.add_messages([self._tool_call_message(call["tool_name"], call["arguments"])])
