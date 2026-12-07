"""MyDialogSLMAgent — dialogue (multi-user-turn) schema-driven SLM agent.

Port of the tau2-bench SchemaUserAgent control layer onto ToolSandbox's
MULTIPLE_USER_TURN scenarios. Same three-role loop as MySLMAgent
(MacroInit / Executor / StateUpdater) plus the dialogue seam:

* every user message after the opening runs a DIALOGUE StateUpdater that maps
  the user's casual wording onto the family's ``user_fields`` (allow-listed
  patch paths, same mechanism as the tool-result StateUpdater);
* two dialogue subtask types: ``ASK_USER`` (one short elicitation question,
  bounded asks so a no-more-info user can't loop us) and ``SAY`` (one
  intermediate message, e.g. answering "who are my friends?" mid-episode);
* dynamic scheduling: the walk is gated by ``when`` predicates over
  task_state — a subtask whose gate is not yet satisfied WAITS for the next
  user turn (default) or is skipped (``"gate": "skip"``), instead of the
  positional fall-through of the solo walk. A stall watchdog bounds turns
  where nothing is eligible, then answers with what we have.

Specs: the same task_spec/subtask_spec as MySLMAgent, with multi-user
families keyed by full scenario name (longest-prefix match picks them over
the base family).
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from typing import Any, Optional

from tool_sandbox.common.execution_context import RoleType
from tool_sandbox.common.message_conversion import Message
from schemaflex.toolsandbox.schema_single_agent import (
    MySLMAgent,
    _apply_patch_ops,
    eval_pred,
)

LOGGER = logging.getLogger(__name__)

# Elicitation bounds: how many times ASK_USER may re-ask before the walk moves
# on, and how many no-progress (nothing eligible) user turns before we answer
# with what we have. Both are the tau2 give-up idea, sized for ToolSandbox's
# short episodes.
_MAX_ASKS = 3
_MAX_STALL = 3

_USER_TURN_SYSTEM = """You are the STATE_UPDATER in a schema-driven personal-assistant loop.
The user just sent a new message IN THEIR OWN WORDS. Read it and emit patch operations
that update the machine-tracked task_state, following the update rules.

Output a single JSON object and NOTHING else:
{"patch_ops": [ {"op": "set", "path": "task_state.<field>", "value": <v>}, ... ]}

Hard rules:
- Emit a "set" op ONLY for the paths listed under ALLOWED PATHS. Never write any other path.
- The user speaks casually; map their wording onto each field's value space.
- If the message genuinely says nothing about a field, omit it (do not guess).
- No markdown, no comments, no prose — JSON object only."""

_USER_TURN_USER = """Update rules:
{rules}

ALLOWED PATHS (you may only 'set' these):
{allowed_paths}

Current task_state:
{task_state}

Your previous message to the user was:
{last_agent}

The user just replied:
{reply}

Return the patch_ops JSON now."""

_SPEAK_SYSTEM = """You are a personal assistant talking with a user. Write your next message
following the rules EXACTLY, substituting values from task_state.
One or two short sentences. No markdown, no JSON, no lists, no preamble."""

_SPEAK_USER = """Rules for this message:
{rules}

Current task_state:
{task_state}

The user's last message was:
{last_user}

Write the message now."""


class MyDialogSLMAgent(MySLMAgent):
    """Dialogue schema agent for MULTIPLE_USER_TURN scenarios."""

    def reset(self) -> None:
        super().reset()
        self.user_seen = 0  # user->agent messages already ingested
        self.asked: dict[str, int] = defaultdict(int)
        self.stall = 0

    # -- dialogue state updater ---------------------------------------------- #

    def _user_turn_update(self, reply: str, last_agent: str) -> list[str]:
        family = self._family()
        user_fields = family.get("user_fields", [])
        rules = family.get("user_turn_rules", [])
        if not user_fields or not rules:
            self.user_notes.append(reply)
            return []
        allowed = [{"op": "set", "path": f"task_state.{f}"} for f in user_fields]
        user = _USER_TURN_USER.format(
            rules="\n".join(f"- {r}" for r in rules),
            allowed_paths="\n".join(f"- task_state.{f}" for f in user_fields),
            task_state=json.dumps(self.task_state, ensure_ascii=False),
            last_agent=last_agent or "(none)",
            reply=reply,
        )
        obj = self._ask_json(_USER_TURN_SYSTEM, user, call_name="user_turn_updater")
        ops = obj.get("patch_ops") if isinstance(obj, dict) else None
        if isinstance(ops, dict):
            ops = [ops]
        if not isinstance(ops, list):
            return []
        written = _apply_patch_ops(self.task_state, ops, allowed)
        LOGGER.debug("[user_turn] wrote %s", written)
        return written

    # -- ask / say phrasing --------------------------------------------------- #

    def _speak(self, rules: list, last_user: str, call_name: str) -> str:
        user = _SPEAK_USER.format(
            rules="\n".join(f"- {r}" for r in rules),
            task_state=json.dumps(self.task_state, ensure_ascii=False),
            last_user=last_user or "(none)",
        )
        text = self._chat(_SPEAK_SYSTEM, user, call_name=call_name)
        return text or "Could you tell me a bit more?"

    # -- dynamic walk ---------------------------------------------------------- #

    def _walk(self) -> tuple[str, Optional[dict]]:
        """Return ("run"|"wait"|"finish", sequence entry)."""
        for st in self._family()["base_subtask_sequence"]:
            name = st["name"]
            if self.subtask_done.get(name):
                continue
            spec = self.subtask_spec.get(st["subtask_type"], {})
            done_when = st.get("done_when_all") or spec.get("done_when_all", [])
            if done_when and eval_pred(done_when, self.task_state):
                self.subtask_done[name] = True
                continue
            if eval_pred(st.get("when", "always"), self.task_state):
                return "run", st
            if st.get("gate") == "skip":
                continue
            return "wait", st
        return "finish", None

    # -- helpers ---------------------------------------------------------------- #

    def _to_user(self, text: str) -> None:
        self.add_messages(
            [Message(sender=self.role_type, recipient=RoleType.USER, content=text)]
        )

    def _last_text(self, messages: list[Message], sender: RoleType) -> str:
        for m in reversed(messages):
            if m.sender == sender and m.recipient in (RoleType.USER, RoleType.AGENT):
                return m.content or ""
        return ""

    def _finish(self, ticket: str) -> None:
        self.task_state["resolved"] = True
        self.finished = True
        self._to_user(self._final_answer(ticket))

    # -- main loop --------------------------------------------------------------- #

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

        # 1) INGEST new user messages: opening -> MacroInit; later -> dialogue
        #    StateUpdater over the family's user_fields.
        new_user = user_msgs[self.user_seen :]
        self.user_seen = len(user_msgs)
        for m in new_user:
            if not self.initialized:
                self._macro_init(m.content or "")
            else:
                written = self._user_turn_update(m.content or "", last_agent)
                if written:
                    self.stall = 0

        # 2) INGEST a tool result -> tool StateUpdater; completion / attempts cap.
        last = messages[-1]
        last_result: Optional[str] = None
        if last.sender == RoleType.EXECUTION_ENVIRONMENT and self.pending is not None:
            last_result = last.content or ""
            pending = self.pending
            self.pending = None
            self._state_update(pending, last_result)
            self.stall = 0
            spec = self.subtask_spec.get(pending["subtask_type"], {})
            entry = next(
                (
                    st
                    for st in self._family()["base_subtask_sequence"]
                    if st["name"] == pending["subtask"]
                ),
                {},
            )
            done_when = entry.get("done_when_all") or spec.get("done_when_all", [])
            if done_when and eval_pred(done_when, self.task_state):
                self.subtask_done[pending["subtask"]] = True
            elif self.subtask_attempts[pending["subtask"]] >= 3:
                LOGGER.warning(
                    "[dialog] %s not done after 3 attempts; forcing done",
                    pending["subtask"],
                )
                self.subtask_done[pending["subtask"]] = True

        # 3) SCHEDULE: walk the gated sequence.
        for _ in range(len(self._family()["base_subtask_sequence"]) + 2):
            action, st = self._walk()

            if action == "finish":
                self._finish(ticket)
                return

            if action == "wait":
                # Nothing eligible: the gate needs information only the user can
                # give. If they just spoke and we still can't move, ask a
                # clarifying question (bounded), then answer with what we have.
                self.stall += 1
                if self.stall > _MAX_STALL:
                    self._finish(ticket)
                    return
                rules = st.get("ask_rules") or st.get("say_rules") or [
                    f"Politely ask the user for what is needed to proceed with: "
                    f"{self.subtask_spec.get(st['subtask_type'], {}).get('goal_template', st['name'])}."
                ]
                self._to_user(self._speak(rules, last_user, call_name="clarify"))
                return

            stype = st["subtask_type"]
            name = st["name"]

            if stype == "RESPOND":
                self.subtask_done[name] = True
                self._finish(ticket)
                return

            if stype == "SAY":
                self.subtask_done[name] = True
                self._to_user(self._speak(st.get("say_rules", []), last_user, call_name="say"))
                return

            if stype == "ASK_USER":
                self.asked[name] += 1
                if self.asked[name] > _MAX_ASKS:
                    # The user can't (or won't) fill it; move on with what we have.
                    self.subtask_done[name] = True
                    continue
                self._to_user(self._speak(st.get("ask_rules", []), last_user, call_name="ask"))
                return

            # Tool subtask: inherited executor -> one tool call.
            self.subtask_attempts[name] += 1
            call = self._executor(st, ticket, last_result)
            if call is None:
                self._finish(ticket)
                return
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

        # Walk budget exhausted (should not happen): answer with what we have.
        self._finish(ticket)
