# For licensing see accompanying LICENSE file.
"""HiAgent baseline agent for the local SLM (no schema).

Implements HiAgent (ACL 2025, arXiv:2408.09559) on top of the
ReAct baseline (tool_sandbox/roles/react_slm_agent.py): the model formulates a
SUBGOAL before each action, and when it moves on to a new subgoal the
action-observation pairs of the finished subgoal are replaced in working
memory by an LLM-generated summary ("memory chunking"). Only the current
subgoal's detailed trajectory stays verbatim. A retrieval meta-action lets the
model recover the full trajectory of a past subgoal when the summary is not
enough (the paper's trajectory-retrieval module).

Same endpoint and prompted-JSON wire protocol as the ReAct baseline, with one
extra field / meta-action:
  {"subgoal": "<current subgoal>", "tool_name": ..., "arguments": {...}}
  {"subgoal": "<current subgoal>", "retrieve_subgoal": <index>}
  {"answer": "<final reply to the user>"}

This is the "SLM-HiAgent (Baseline)" row of the report.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from tool_sandbox.common.execution_context import RoleType
from tool_sandbox.common.message_conversion import Message
from baselines.toolsandbox.react_slm_agent import ReActSLMAgent
from schemaflex.toolsandbox.schema_single_agent import (
    _extract_json,
    _record_usage,
    _strip_think,
)

_SYSTEM = """You are a helpful personal assistant. You can use the tools below to fulfil the \
user's request. You work hierarchically: first formulate the SUBGOAL you are pursuing, then act.
Your reply must be ONE JSON object and nothing else:
- To call a tool:   {{"subgoal": "<short name of the current subgoal>", "tool_name": "<tool name>", "arguments": {{...}}}}
- To re-read the full detail of a finished subgoal (only if its summary is not enough): \
{{"subgoal": "<current subgoal>", "retrieve_subgoal": <index number from the summary line>}}
- To reply to the user (only when the task is fully done or impossible): {{"answer": "<one short sentence>"}}

Rules:
- Keep the same "subgoal" string while you are still working on it; change it only when you \
start a genuinely new subgoal. Finished subgoals are shown to you as one-line summaries.
- Call ONE tool at a time and wait for its result before deciding the next step.
- Use only the tools listed. Match every argument's name and type to its JSON schema exactly.
- Never invent values: look them up with the search tools first.
- Do not ask the user for information you can obtain with a tool.
- No markdown, no prose outside the JSON object.

Available tools:
{tools}"""

_SUMMARY_PROMPT = """Summarize the following completed subgoal trajectory in ONE short sentence. \
Keep every concrete value that later steps may need (ids, phone numbers, timestamps, names, \
tool results). Output the sentence only, no JSON, no markdown.

Subgoal: {subgoal}
Trajectory:
{trajectory}"""


class HiAgentSLMAgent(ReActSLMAgent):
    """HiAgent baseline: ReAct + subgoal-chunked working memory on local vLLM."""

    def __init__(
        self,
        model_name: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> None:
        super().__init__(model_name=model_name, base_url=base_url, api_key=api_key)
        # Completed subgoals: [{"subgoal", "summary", "pairs": [(assistant, user), ...]}]
        self._done_subgoals: list[dict] = []
        self._current_subgoal: Optional[str] = None
        # Number of sandbox tool-turn pairs already folded into _done_subgoals /
        # attributed to the current subgoal, to keep state in sync with the log.
        self._consumed_pairs: int = 0
        self._current_pairs: list[tuple[dict, dict]] = []
        self._retrieved: set[int] = set()

    # ------------------------------------------------------------------ memory

    def _tool_turn_pairs(self, messages: list[Message]) -> list[tuple[dict, dict]]:
        """Extract (tool-call, tool-result) chat pairs from the sandbox log."""
        pairs: list[tuple[dict, dict]] = []
        pending: Optional[dict] = None
        for m in messages:
            if m.sender == RoleType.AGENT and m.recipient == RoleType.EXECUTION_ENVIRONMENT:
                call = {
                    "tool_name": m.openai_function_name,
                    "arguments": self._args_from_code(m.content or ""),
                }
                if self._current_subgoal:
                    call["subgoal"] = self._current_subgoal
                pending = {"role": "assistant", "content": json.dumps(call)}
            elif m.sender == RoleType.EXECUTION_ENVIRONMENT and m.recipient == RoleType.AGENT:
                if pending is not None:
                    pairs.append(
                        (pending, {"role": "user", "content": f"TOOL RESULT:\n{m.content or ''}"})
                    )
                    pending = None
        return pairs

    def _sync_pairs(self, messages: list[Message]) -> None:
        """Attribute tool turns that happened since the last respond() call to
        the current subgoal."""
        pairs = self._tool_turn_pairs(messages)
        new = pairs[self._consumed_pairs :]
        self._current_pairs.extend(new)
        self._consumed_pairs = len(pairs)

    def _summarize(self, subgoal: str, pairs: list[tuple[dict, dict]]) -> str:
        trajectory = "\n".join(
            f"ACTION: {a['content']}\nOBSERVATION: {o['content']}" for a, o in pairs
        )
        response = self._completion(
            [
                {
                    "role": "user",
                    "content": _SUMMARY_PROMPT.format(subgoal=subgoal, trajectory=trajectory),
                }
            ]
        )
        _record_usage(self.scenario_name or "default", "hiagent_summary", response)
        return _strip_think(response.choices[0].message.content or "").strip() or subgoal

    def _close_current_subgoal(self) -> None:
        if self._current_subgoal is None or not self._current_pairs:
            self._current_subgoal = None
            self._current_pairs = []
            return
        summary = self._summarize(self._current_subgoal, self._current_pairs)
        self._done_subgoals.append(
            {
                "subgoal": self._current_subgoal,
                "summary": summary,
                "pairs": self._current_pairs,
            }
        )
        self._current_subgoal = None
        self._current_pairs = []

    def _on_model_subgoal(self, subgoal: Optional[str]) -> None:
        """Called with the subgoal the model just declared; rolls memory chunks."""
        if not subgoal or not isinstance(subgoal, str):
            return
        if self._current_subgoal is None:
            self._current_subgoal = subgoal
        elif subgoal.strip().lower() != self._current_subgoal.strip().lower():
            self._close_current_subgoal()
            self._current_subgoal = subgoal
        self._retrieved.clear()

    # ----------------------------------------------------------------- history

    def _llm_history(self, messages: list[Message]) -> list[dict]:
        """HiAgent working memory: user turns + finished-subgoal summaries +
        the current subgoal's verbatim trajectory."""
        self._sync_pairs(messages)
        history: list[dict] = [
            {"role": "system", "content": _SYSTEM.format(tools=self._tools_json())}
        ]
        # User-facing turns are never compressed (multi-user scenarios depend
        # on them); tool turns are re-injected from our chunked memory instead
        # of the raw log.
        for m in messages:
            if m.sender == RoleType.USER and m.recipient == RoleType.AGENT:
                history.append({"role": "user", "content": m.content or ""})
            elif m.sender == RoleType.AGENT and m.recipient == RoleType.USER:
                history.append(
                    {"role": "assistant", "content": json.dumps({"answer": m.content or ""})}
                )
        if self._done_subgoals:
            lines = [
                f"[{i}] {d['subgoal']}: {d['summary']}"
                for i, d in enumerate(self._done_subgoals)
            ]
            history.append(
                {
                    "role": "user",
                    "content": "FINISHED SUBGOALS (summaries):\n" + "\n".join(lines),
                }
            )
        for i in sorted(self._retrieved):
            if 0 <= i < len(self._done_subgoals):
                d = self._done_subgoals[i]
                detail = "\n".join(
                    f"ACTION: {a['content']}\nOBSERVATION: {o['content']}"
                    for a, o in d["pairs"]
                )
                history.append(
                    {
                        "role": "user",
                        "content": f"RETRIEVED SUBGOAL [{i}] {d['subgoal']} full trajectory:\n{detail}",
                    }
                )
        for assistant_msg, observation_msg in self._current_pairs:
            history.append(assistant_msg)
            history.append(observation_msg)
        return history

    # ----------------------------------------------------------------- respond

    def respond(self, ending_index: Optional[int] = None) -> None:
        messages = self.get_messages(ending_index=ending_index)
        self.messages_validation(messages=messages)
        messages = self.filter_messages(messages=messages)
        if messages[-1].sender == RoleType.SYSTEM:
            return

        history = self._llm_history(messages)
        text = ""
        obj: Optional[dict] = None
        # Outer loop also covers the retrieval meta-action (resolved locally
        # without touching the sandbox log).
        for _ in range(4):
            response = self._completion(history)
            _record_usage(self.scenario_name or "default", "hiagent", response)
            text = _strip_think(response.choices[0].message.content or "")
            obj = _extract_json(text)
            if obj is None:
                history = history + [
                    {"role": "assistant", "content": text},
                    {
                        "role": "user",
                        "content": "That was not valid. Return ONLY one JSON object: "
                        '{"subgoal": ..., "tool_name": ..., "arguments": {...}} or {"answer": "..."}.',
                    },
                ]
                continue
            if "retrieve_subgoal" in obj:
                try:
                    idx = int(obj["retrieve_subgoal"])
                except (TypeError, ValueError):
                    idx = -1
                self._on_model_subgoal(obj.get("subgoal"))
                if 0 <= idx < len(self._done_subgoals) and idx not in self._retrieved:
                    self._retrieved.add(idx)
                    history = self._llm_history(messages)
                    obj = None
                    continue
                history = history + [
                    {"role": "assistant", "content": text},
                    {
                        "role": "user",
                        "content": "Invalid or repeated retrieve_subgoal index. "
                        "Act with a tool call or answer the user.",
                    },
                ]
                obj = None
                continue
            break

        available = self.get_available_tools()
        if isinstance(obj, dict):
            tool_name = obj.get("tool_name") or obj.get("name") or obj.get("tool")
            if tool_name in available:
                self._on_model_subgoal(obj.get("subgoal"))
                arguments = obj.get("arguments", obj.get("args", {}))
                if isinstance(arguments, str):
                    arguments = _extract_json(arguments) or {}
                if not isinstance(arguments, dict):
                    arguments = {}
                arguments = {k: v for k, v in arguments.items() if v is not None}
                self.add_messages([self._tool_call_message(tool_name, arguments)])
                return
            answer = obj.get("answer")
            if isinstance(answer, str) and answer:
                self.add_messages(
                    [Message(sender=self.role_type, recipient=RoleType.USER, content=answer)]
                )
                return

        self.add_messages(
            [
                Message(
                    sender=self.role_type,
                    recipient=RoleType.USER,
                    content=text or "I could not complete the request.",
                )
            ]
        )
