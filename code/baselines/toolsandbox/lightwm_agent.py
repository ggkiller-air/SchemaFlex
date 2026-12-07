"""LightWM baseline for ToolSandbox — SchemaFlex's foundation layer, ablated.

LightWM = the working-memory base layer of SchemaFlex (mirrors SOPBench's
``lightwm_agent.py``): the SLM keeps a structured working memory and Python
walks a FIXED, offline-compiled subtask sequence. Relative to
``schema_single_agent.MySLMAgent`` / ``schema_dialog_agent.MyDialogSLMAgent``
this baseline REMOVES every dynamic / self-correcting mechanism:

  1. Fixed subtask sequence, no runtime add/remove/reorder:
       - the walk is strictly positional over ``base_subtask_sequence``; a
         subtask whose ``when`` predicate is False at visit time is skipped
         PERMANENTLY (deterministic branch), never revisited later — no
         gate-and-WAIT dispatch, no stall watchdog, no re-sorting;
       - each subtask executes at most ONCE: after its single tool call it is
         marked done unconditionally (no ``done_when_all`` retry loop, no
         _MAX_SUBTASK_ATTEMPTS re-runs);
       - ASK_USER asks exactly once (no bounded re-ask loop).
  2. Single-shot extraction, no error correction:
       - every LLM structured-extraction call is ONE attempt
         (max_retries=1): no invalid-JSON feedback retry (_JSON_RETRIES -> 0);
       - no templated base-action fallback when the executor emits an
         unparseable / invalid tool call — the subtask simply FAILS and the
         fixed walk moves on (nothing rescues it);
       - no gap-fill re-extraction, no verifier, no state-repair, no
         large-model side calls (none exist in this arm to begin with).
  3. Deterministic working memory:
       - ``task_state`` is only ever written through the rule-checked
         ``patch_ops`` allow-list filter + Python type coercion; the raw
         transcript is never rewritten and there is no LLM summarization.
  4. All enhancement levers are structurally absent in this file (this arm
     has no REPLAN/GROUND/ELICIT/SEQ/SHOTGUN/SAGE/SUPERVISOR/DIAG switches;
     the mechanisms they would toggle are deleted, not just disabled).

It KEEPS (LightWM's own machinery, identical prompts and specs):
  - the deterministic predicate DSL (``when`` evaluation in Python),
  - allow-list patch application, type coercion, vocabulary normalization,
  - single-shot MacroInit / StateUpdater / dialogue-StateUpdater extraction,
  - the same task_spec/subtask_spec artifacts and prompt templates as
    SchemaFlex — the model sees EXACTLY the same information (no GT fields).

Two classes:
  * ``LightWMAgent``       — single-user scenarios (vs MySLMAgent)
  * ``LightWMDialogAgent`` — MULTIPLE_USER_TURN scenarios (vs MyDialogSLMAgent)
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any, Optional

from tool_sandbox.common.execution_context import RoleType
from tool_sandbox.common.message_conversion import Message
from schemaflex.toolsandbox.schema_dialog_agent import MyDialogSLMAgent
from schemaflex.toolsandbox.schema_single_agent import (
    _EXECUTOR_SYSTEM,
    _EXECUTOR_USER,
    MySLMAgent,
    _extract_json,
    _record_usage,
    _strip_think,
    eval_pred,
)

LOGGER = logging.getLogger(__name__)

METHOD_NAME = "LightWM"


class LightWMAgent(MySLMAgent):
    """Single-user LightWM agent (see module docstring for the ablation list)."""

    def reset(self) -> None:
        super().reset()
        # Termination/diagnostic counters, surfaced by the eval runner.
        self.diag: Counter = Counter()

    # -- 2. single-shot extraction: ONE attempt, no invalid-JSON feedback ----- #

    def _ask_json(self, system: str, user: str, call_name: str) -> Optional[dict]:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        response = self._completion(messages)
        _record_usage(self.scenario_name or "default", call_name, response)
        text = _strip_think(response.choices[0].message.content or "")
        obj = _extract_json(text)
        if obj is None:
            self.diag[f"json_fail_{call_name}"] += 1
            LOGGER.warning("[%s] invalid JSON, single-shot: treated as failure", call_name)
        return obj

    # -- 2. executor without the templated base-action fallback --------------- #

    def _executor(
        self, subtask: dict, ticket: str, last_result: Optional[str]
    ) -> Optional[dict]:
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
            arguments = {k: v for k, v in arguments.items() if v is not None}
            return {"tool_name": tool_name, "arguments": arguments}
        # LightWM: extraction failed -> the subtask fails. No templated rescue.
        self.diag["executor_fail_no_rescue"] += 1
        LOGGER.warning(
            "[executor] %s: invalid tool call, LightWM does not rescue (subtask failed)",
            subtask["name"],
        )
        return None

    # -- 1. fixed positional walk --------------------------------------------- #

    def _next_fixed_subtask(self) -> Optional[dict]:
        """First unvisited entry; a False ``when`` skips it PERMANENTLY."""
        for st in self._family()["base_subtask_sequence"]:
            if self.subtask_done.get(st["name"]):
                continue
            if not eval_pred(st.get("when", "always"), self.task_state):
                self.subtask_done[st["name"]] = True
                self.diag["when_skipped"] += 1
                continue
            return st
        return None

    def _finish(self, ticket: str) -> None:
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

    def respond(self, ending_index: Optional[int] = None) -> None:
        messages = self.get_messages(ending_index=ending_index)
        self.messages_validation(messages=messages)
        messages = self.filter_messages(messages=messages)
        if messages[-1].sender == RoleType.SYSTEM:
            return

        ticket = self._ticket(messages)
        if not self.initialized:
            self._macro_init(ticket)  # single-shot via the overridden _ask_json

        last = messages[-1]
        last_result: Optional[str] = None

        # Ingest a tool result -> single-shot StateUpdater; the subtask is done
        # after its ONE attempt regardless of done_when_all (no retry loop).
        if last.sender == RoleType.EXECUTION_ENVIRONMENT and self.pending is not None:
            last_result = last.content or ""
            pending = self.pending
            self.pending = None
            self._state_update(pending, last_result)
            self.subtask_done[pending["subtask"]] = True
        elif last.sender == RoleType.USER and self.initialized and last.content != ticket:
            # Raw text passthrough only (no LLM summary of the transcript).
            self.user_notes.append(last.content)

        # Fixed walk: run the next eligible subtask; a failed executor
        # extraction marks the subtask failed and the walk moves on.
        for _ in range(len(self._family()["base_subtask_sequence"]) + 1):
            subtask = self._next_fixed_subtask()
            if subtask is None or subtask["subtask_type"] == "RESPOND":
                if subtask is not None:
                    self.subtask_done[subtask["name"]] = True
                self.diag["finish_respond"] += 1
                self._finish(ticket)
                return
            call = self._executor(subtask, ticket, last_result)
            if call is None:
                self.subtask_done[subtask["name"]] = True  # failed, not rescued
                continue
            self.pending = {
                "subtask": subtask["name"],
                "subtask_type": subtask["subtask_type"],
                "tool_name": call["tool_name"],
                "arguments": call["arguments"],
            }
            self.add_messages(
                [self._tool_call_message(call["tool_name"], call["arguments"])]
            )
            return
        self._finish(ticket)  # unreachable in practice


class LightWMDialogAgent(LightWMAgent, MyDialogSLMAgent):
    """Multi-user LightWM agent.

    MRO puts LightWMAgent first, so ``_ask_json`` (single-shot) and
    ``_executor`` (no rescue) ablate MyDialogSLMAgent's inherited machinery;
    ``_user_turn_update`` / ``_speak`` / ``reset`` come from MyDialogSLMAgent
    unchanged (the dialogue StateUpdater therefore runs single-shot too).

    Removed here relative to MyDialogSLMAgent: the gate-and-WAIT dynamic
    dispatch, the stall watchdog, and the bounded ASK_USER re-ask loop.
    ASK_USER/SAY stay in the fixed sequence but fire exactly once each.
    """

    def respond(self, ending_index: Optional[int] = None) -> None:
        messages = self.get_messages(ending_index=ending_index)
        self.messages_validation(messages=messages)
        messages = self.filter_messages(messages=messages)
        if messages[-1].sender == RoleType.SYSTEM:
            return

        user_msgs = [
            m
            for m in messages
            if m.sender == RoleType.USER and m.recipient == RoleType.AGENT
        ]
        ticket = user_msgs[0].content if user_msgs else ""
        last_user = user_msgs[-1].content if user_msgs else ""
        last_agent = self._last_text(messages, self.role_type)

        # Ingest new user messages: opening -> MacroInit; later -> single-shot
        # dialogue StateUpdater over the family's user_fields allow-list.
        new_user = user_msgs[self.user_seen :]
        self.user_seen = len(user_msgs)
        for m in new_user:
            if not self.initialized:
                self._macro_init(m.content or "")
            else:
                self._user_turn_update(m.content or "", last_agent)

        # Ingest a tool result -> single-shot StateUpdater; done after ONE try.
        last = messages[-1]
        last_result: Optional[str] = None
        if last.sender == RoleType.EXECUTION_ENVIRONMENT and self.pending is not None:
            last_result = last.content or ""
            pending = self.pending
            self.pending = None
            self._state_update(pending, last_result)
            self.subtask_done[pending["subtask"]] = True

        # Fixed positional walk: no WAIT, no watchdog, one shot per subtask.
        for _ in range(len(self._family()["base_subtask_sequence"]) + 1):
            st = self._next_fixed_subtask()
            if st is None:
                self.diag["finish_sequence_end"] += 1
                self._finish(ticket)
                return
            stype = st["subtask_type"]
            name = st["name"]

            if stype == "RESPOND":
                self.subtask_done[name] = True
                self.diag["finish_respond"] += 1
                self._finish(ticket)
                return

            if stype == "SAY":
                self.subtask_done[name] = True
                self._to_user(self._speak(st.get("say_rules", []), last_user, call_name="say"))
                return

            if stype == "ASK_USER":
                # Ask exactly once; done immediately (no re-ask loop).
                self.subtask_done[name] = True
                self.diag["ask_user_once"] += 1
                self._to_user(self._speak(st.get("ask_rules", []), last_user, call_name="ask"))
                return

            call = self._executor(st, ticket, last_result)
            if call is None:
                self.subtask_done[name] = True  # failed, not rescued
                continue
            self.pending = {
                "subtask": name,
                "subtask_type": stype,
                "tool_name": call["tool_name"],
                "arguments": call["arguments"],
            }
            self.add_messages(
                [self._tool_call_message(call["tool_name"], call["arguments"])]
            )
            return
        self._finish(ticket)
