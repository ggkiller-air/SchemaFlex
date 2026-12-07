"""SchemaUserLightWMAgent — LightWM baseline for the dialogue (user-sim) setting.

LightWM = the working-memory foundation layer of SchemaFlex (see
PAPER_FINDINGS.md §2.1 "LightWM/ESSA" and the SOPBench arm in
guoyl/SOPBench/lightwm_agent.py): a FIXED subtask sequence plus a lightweight
DETERMINISTIC working memory. Relative to the full SchemaFlex stack
(schema_user_agent.py) this baseline REMOVES everything dynamic:

  - no LLM planner / macro-init side call (the plan is a hard-coded constant);
  - no error-correction or state-repair (no StateUpdater, no retry-with-
    feedback, no gap-fill, no verifier, no big-model side call);
  - no REPLAN / GROUND / ELICIT / SEQ / SHOTGUN / SAGE / SUPERVISOR / DIAG —
    none of the SCHEMAFLEX_* levers are read by this agent.

What it KEEPS is LightWM's own machinery, adapted to dialogue:

  - a fixed 6-subtask plan, walked deterministically in Python (rule-based
    phase advancement, see _plan_status);
  - a working memory whose every field is extracted by RULES ONLY (regex /
    verbatim truncation / tool-name classification) from the visible
    transcript — never by an LLM summary;
  - each turn, ``<lightwm_fixed_plan>`` + ``<lightwm_working_memory>`` are
    injected into the model's working context as ONE trailing system message
    built at call time. ``state.messages`` (the raw transcript) is NEVER
    modified, so results.json trajectories stay byte-identical in format to
    the plain llm_agent.

Otherwise the agent is exactly the plain function-calling LLMAgent: one LLM
call per turn (message OR tool call), tools = the account/billing tools.

Registered as ``schema_user_lightwm_agent``.
"""

from __future__ import annotations

import json
import re
from typing import List, Optional

from tau2.agent.base_agent import ValidAgentInputMessage
from tau2.agent.llm_agent import (
    AGENT_INSTRUCTION,
    SYSTEM_PROMPT,
    LLMAgent,
    LLMAgentState,
)
from tau2.data_model.message import (
    AssistantMessage,
    MultiToolMessage,
    SystemMessage,
    ToolMessage,
    UserMessage,
)
from tau2.utils.llm_utils import generate

# --------------------------------------------------------------------------- #
# Fixed subtask sequence (hard-coded; no LLM planner, nothing added/removed
# at runtime)
# --------------------------------------------------------------------------- #

LIGHTWM_FIXED_PLAN: List[str] = [
    "identify_customer_and_line",
    "understand_reported_issue",
    "inspect_account_service_and_device_state",
    "apply_policy_allowed_fix",
    "verify_resolution",
    "close_conversation",
]

_LIGHTWM_INSTRUCTION = """
You work through a FIXED plan of subtasks, in order (it is shown to you every
turn in <lightwm_fixed_plan>, together with a machine-tracked
<lightwm_working_memory>). Focus on the current subtask; do not skip ahead.
The working memory is extracted mechanically from the conversation — trust it
for facts already established (e.g. the customer's phone number) instead of
asking again.
""".strip()

# --------------------------------------------------------------------------- #
# Deterministic extraction rules (regex / keyword / verbatim truncation only)
# --------------------------------------------------------------------------- #

_PHONE_RE = re.compile(r"\+?\d[\d\-\.\s\(\)]{7,}\d")
_CUSTOMER_ID_RE = re.compile(r"[\"']?customer_id[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9\-_]+)")
_LINE_ID_RE = re.compile(r"[\"']?line_id[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9\-_]+)")

# issue keyword buckets, first match wins (checked in this order)
_ISSUE_BUCKETS = [
    ("mms", ("mms", "picture message", "multimedia message")),
    ("mobile_data", ("mobile data", "internet", "data connection", "data is",
                     "roaming", "slow data", "no data", "4g", "5g", "lte")),
    ("service", ("no service", "signal", "can't call", "cannot call",
                 "can't make calls", "cannot make calls", "no bars", "dropped")),
    ("billing", ("bill", "payment", "overdue", "suspended", "charge")),
]

# user-said-they-did-a-device-action keywords (rule for phase 4 done)
_DEVICE_DONE_KWS = (
    "turned on", "turned off", "enabled", "disabled", "rebooted", "restarted",
    "reset", "switched", "toggled", "changed it", "i did", "done", "it's on",
    "it's off", "its on", "its off",
)

# user-confirms-resolution keywords (rule for phase 5 done)
_RESOLVED_KWS = (
    "working now", "works now", "it works", "it's working", "its working",
    "fixed", "resolved", "back to normal", "can send", "loads now",
    "have service", "have signal", "connected now", "no longer",
)

# read-only tool prefixes; anything else that runs is treated as a fix/write
_READ_PREFIXES = ("get_", "check_", "list_", "calculate_", "assert_", "search_")
_NON_FIX_TOOLS = ("transfer_to_human_agents",)


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _tool_kind(name: str) -> str:
    if name.startswith(_READ_PREFIXES):
        return "read"
    if name in _NON_FIX_TOOLS:
        return "other"
    return "write"


def _truncate(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


class _Memory:
    """Deterministic working memory, rebuilt from the raw transcript each turn."""

    def __init__(self):
        self.phone_number: Optional[str] = None
        self.customer_id: Optional[str] = None
        self.line_id: Optional[str] = None
        self.issue_hint: str = "unknown"
        self.n_user_msgs: int = 0
        self.reads_attempted: int = 0
        self.reads_ok: int = 0
        self.writes_ok: int = 0
        self.tool_log: List[str] = []  # "name -> ok|error"
        self.user_did_device_action: bool = False
        self.user_confirmed_resolution: bool = False
        self.last_user_reply: str = ""


def build_memory(messages) -> _Memory:
    """RULES ONLY: regex, keyword match, tool-name classification, verbatim
    truncation. No LLM is ever called here."""
    mem = _Memory()
    tool_results = {}  # tool_call id -> ToolMessage
    for m in messages:
        if isinstance(m, ToolMessage):
            tool_results[m.id] = m

    for m in messages:
        if isinstance(m, UserMessage) and m.content:
            text = m.content
            low = text.lower()
            mem.n_user_msgs += 1
            mem.last_user_reply = _truncate(text, 200)
            if mem.phone_number is None:
                pm = _PHONE_RE.search(text)
                if pm and 10 <= len(_digits(pm.group(0))) <= 12:
                    mem.phone_number = _digits(pm.group(0))
            if mem.issue_hint == "unknown":
                for bucket, kws in _ISSUE_BUCKETS:
                    if any(k in low for k in kws):
                        mem.issue_hint = bucket
                        break
            if any(k in low for k in _DEVICE_DONE_KWS):
                mem.user_did_device_action = True
            if any(k in low for k in _RESOLVED_KWS):
                mem.user_confirmed_resolution = True
        elif isinstance(m, AssistantMessage) and m.tool_calls:
            for tc in m.tool_calls:
                res = tool_results.get(tc.id)
                ok = res is not None and not res.error
                kind = _tool_kind(tc.name)
                if kind == "read":
                    mem.reads_attempted += 1
                    mem.reads_ok += int(ok)
                elif kind == "write" and ok:
                    mem.writes_ok += 1
                mem.tool_log.append(f"{tc.name} -> {'ok' if ok else 'error'}")
                # ids from tool args the agent itself passed (already grounded)
                for key, attr in (("customer_id", "customer_id"), ("line_id", "line_id"),
                                  ("phone_number", "phone_number")):
                    v = (tc.arguments or {}).get(key)
                    if v and getattr(mem, attr) is None:
                        setattr(mem, attr, _digits(str(v)) if key == "phone_number" else str(v))
        elif isinstance(m, ToolMessage) and m.content and not m.error:
            if mem.customer_id is None:
                cm = _CUSTOMER_ID_RE.search(m.content)
                if cm:
                    mem.customer_id = cm.group(1)
            if mem.line_id is None:
                lm = _LINE_ID_RE.search(m.content)
                if lm:
                    mem.line_id = lm.group(1)
    return mem


def _plan_status(mem: _Memory) -> List[bool]:
    """Deterministic cumulative done-flags for the fixed plan."""
    p1 = mem.phone_number is not None or mem.customer_id is not None
    p2 = p1 and (mem.issue_hint != "unknown" or mem.n_user_msgs >= 2)
    p3 = p2 and mem.reads_attempted >= 2
    p4 = p3 and (mem.writes_ok >= 1 or mem.user_did_device_action)
    p5 = p4 and mem.user_confirmed_resolution
    p6 = False  # closing is the terminal phase; never auto-done
    return [p1, p2, p3, p4, p5, p6]


def render_working_context(mem: _Memory) -> str:
    done = _plan_status(mem)
    current = next((i for i, d in enumerate(done) if not d), len(LIGHTWM_FIXED_PLAN) - 1)
    plan_lines = [
        f"  {i + 1}. {name} [{'done' if done[i] else ('current' if i == current else 'pending')}]"
        for i, name in enumerate(LIGHTWM_FIXED_PLAN)
    ]
    wm_lines = [
        f"  phone_number: {mem.phone_number or 'unknown'}",
        f"  customer_id: {mem.customer_id or 'unknown'}",
        f"  line_id: {mem.line_id or 'unknown'}",
        f"  issue_hint: {mem.issue_hint}",
        f"  tool_calls: {len(mem.tool_log)} (reads_ok={mem.reads_ok}/{mem.reads_attempted}, fixes_ok={mem.writes_ok})",
        f"  recent_tools: {json.dumps(mem.tool_log[-8:])}",
        f"  user_did_device_action: {mem.user_did_device_action}",
        f"  user_confirmed_resolution: {mem.user_confirmed_resolution}",
        f"  last_user_reply: {json.dumps(mem.last_user_reply)}",
    ]
    return (
        "<lightwm_fixed_plan>\n"
        + "\n".join(plan_lines)
        + f"\ncurrent_subtask: {LIGHTWM_FIXED_PLAN[current]}\n"
        + "</lightwm_fixed_plan>\n"
        + "<lightwm_working_memory>\n"
        + "\n".join(wm_lines)
        + "\n</lightwm_working_memory>\n"
        + "Work on the current subtask now. One message OR one tool call."
    )


# --------------------------------------------------------------------------- #
# Agent
# --------------------------------------------------------------------------- #


class SchemaUserLightWMAgent(LLMAgent[LLMAgentState]):
    """Plain one-call-per-turn agent + fixed plan + deterministic working
    memory injected as a trailing system message at generate time only."""

    @property
    def system_prompt(self) -> str:
        return SYSTEM_PROMPT.format(
            domain_policy=self.domain_policy,
            agent_instruction=AGENT_INSTRUCTION + "\n\n" + _LIGHTWM_INSTRUCTION,
        )

    @classmethod
    def check_valid_task(cls, task) -> bool:
        # Dialogue tasks carry a user_scenario; nothing to assert here.
        return True

    def _generate_next_message(
        self, message: ValidAgentInputMessage, state: LLMAgentState
    ) -> AssistantMessage:
        if isinstance(message, UserMessage) and message.is_audio:
            raise ValueError("User message cannot be audio.")
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)
        # Working context is computed fresh each turn and passed to the LLM
        # call ONLY — the stored transcript (state.messages) is never touched.
        wm_block = render_working_context(build_memory(state.messages))
        messages = (
            state.system_messages
            + state.messages
            + [SystemMessage(role="system", content=wm_block)]
        )
        return generate(
            model=self.llm,
            tools=self.tools,
            messages=messages,
            call_name="agent_response",
            **self.llm_args,
        )


def create_schema_user_lightwm_agent(tools, domain_policy, **kwargs):
    return SchemaUserLightWMAgent(
        tools=tools,
        domain_policy=domain_policy,
        llm=kwargs.get("llm"),
        llm_args=kwargs.get("llm_args"),
    )
