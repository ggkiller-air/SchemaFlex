"""Role adapters. The upstream strict score is always primary."""

from __future__ import annotations

import argparse
import os
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Optional


from openai.types.chat.chat_completion_message_tool_call import (
    ChatCompletionMessageToolCall,
    Function,
)

from tool_sandbox.common.execution_context import DatabaseNamespace, RoleType
from tool_sandbox.common.evaluation import Evaluation
from tool_sandbox.common.message_conversion import (
    Message,
    openai_tool_call_to_python_code,
)
from tool_sandbox.common.scenario import Scenario
from tool_sandbox.roles.execution_environment import ExecutionEnvironment
from tool_sandbox.roles.openai_api_user import OpenAIAPIUser
from baselines.toolsandbox.hiagent_slm_agent import HiAgentSLMAgent
from baselines.toolsandbox.react_slm_agent import ReActSLMAgent
from schemaflex.toolsandbox.schema_single_agent import (
    TOKEN_LEDGER,
    MySLMAgent,
    _strip_think,
)
from schemaflex.toolsandbox.schema_dialog_agent import MyDialogSLMAgent
from rescore_no_phrasing import strip_phrasing


from baselines.toolsandbox.lightwm_agent import LightWMAgent, LightWMDialogAgent

CACHED_INPUT_DISCOUNT = 0.1


class SimulatedUser(OpenAIAPIUser):
    """User simulator on the same local vLLM server, no native tool-calling.

    The stock OpenAIAPIUser terminates the conversation through an
    end_conversation tool call, but the local vLLM server has no tool-call
    parser. This subclass uses a text protocol instead: the model replies with
    the next user message, or with the literal token END_CONVERSATION, which is
    converted into the canonical end_conversation() tool call for the execution
    environment. A hard cap on user replies keeps episodes single-turn-ish.
    """

    max_user_replies = 3

    def __init__(self, model_name: str, base_url: str, api_key: str = "EMPTY") -> None:
        from schemaflex.toolsandbox.schema_single_agent import make_local_client

        self.openai_client = make_local_client(base_url=base_url, api_key=api_key)
        self.model_name = model_name
        self.replies = 0
        self.token_usage = {"input": 0, "output": 0, "calls": 0}

    def _end_conversation_message(self) -> Message:
        available_tool_names = set(self.get_available_tools().keys())
        tool_call = ChatCompletionMessageToolCall(
            id=f"call_{uuid.uuid4().hex[:16]}",
            type="function",
            function=Function(name="end_conversation", arguments="{}"),
        )
        return Message(
            sender=RoleType.USER,
            recipient=RoleType.EXECUTION_ENVIRONMENT,
            content=openai_tool_call_to_python_code(
                tool_call, available_tool_names, execution_facing_tool_name=None
            ),
        )

    def respond(self, ending_index: Optional[int] = None) -> None:
        messages = self.get_messages(ending_index=ending_index)
        self.messages_validation(messages=messages)
        messages = self.filter_messages(messages=messages)
        if messages[-1].sender == RoleType.SYSTEM:
            return
        if self.replies >= self.max_user_replies:
            self.add_messages([self._end_conversation_message()])
            return

        openai_messages = self.to_openai_messages(messages=messages)
        openai_messages.append(
            {
                "role": "system",
                "content": (
                    "Decide User A's next move. If the agent has answered the request, "
                    "completed the task, or clearly cannot proceed, reply with exactly "
                    "END_CONVERSATION and nothing else. Otherwise reply with User A's "
                    "next short message only (no role labels, no quotes)."
                ),
            }
        )
        extra_body = (
            {"chat_template_kwargs": {"enable_thinking": False}}
            if "qwen" in self.model_name.lower()
            else None
        )
        response = self.openai_client.chat.completions.create(
            model=self.model_name,
            messages=openai_messages,
            temperature=0.0,
            timeout=self.timeout,
            extra_body=extra_body,
        )
        usage = getattr(response, "usage", None)
        if usage is not None:
            self.token_usage["input"] += usage.prompt_tokens or 0
            self.token_usage["output"] += usage.completion_tokens or 0
            self.token_usage["calls"] += 1
        text = _strip_think(response.choices[0].message.content or "")
        if not text or "END_CONVERSATION" in text.upper():
            self.add_messages([self._end_conversation_message()])
            return
        self.replies += 1
        self.add_messages(
            [Message(sender=RoleType.USER, recipient=RoleType.AGENT, content=text)]
        )


def run_episode(
    name: str,
    scenario: Scenario,
    output_directory: Path,
    args: argparse.Namespace,
) -> dict[str, Any]:
    agent_cls = {
        "lightwm": LightWMAgent,
        "lightwm_dialog": LightWMDialogAgent,
        "react": ReActSLMAgent,
        "hiagent": HiAgentSLMAgent,
        "dialog": MyDialogSLMAgent,
        "schema": MySLMAgent,
    }[args.agent]
    agent = agent_cls(model_name=args.model, base_url=args.base_url)
    agent.scenario_name = name
    route = "baseline"
    if isinstance(agent, MySLMAgent):
        # No lookup of hidden tool names. Scrambled tools require a dynamic family.
        dynamic = name.endswith("_tool_name_scrambled") or not any(
            name.startswith(family) for family in agent.task_spec
        )
        route = "generic-visible-v1" if dynamic else "generated-family"
        agent.use_generic = dynamic
    user = SimulatedUser(
        model_name=args.user_model,
        base_url=args.user_url,
        api_key=os.environ["USER_API_KEY"],
    )
    user.timeout = args.user_timeout
    user.max_user_replies = args.max_user_replies
    roles = {
        RoleType.USER: user,
        RoleType.EXECUTION_ENVIRONMENT: ExecutionEnvironment(),
        RoleType.AGENT: agent,
    }
    TOKEN_LEDGER.pop(name, None)
    start = time.time()
    record: dict[str, Any] = {"name": name}
    try:
        result = scenario.play_and_evaluate(
            roles=roles, output_directory=output_directory, scenario_name=name
        )
        if not os.getenv("RAPID_API_KEY"):
            history = result.ending_context.get_database(DatabaseNamespace.SANDBOX, get_all_history_snapshots=True)
            if any("RAPID_API_KEY" in error for error in history["tool_call_exception"].drop_nulls()):
                raise RuntimeError("A selected tool required RAPID_API_KEY. Configure it and retry this scenario.")
        strict = result.evaluation_result
        record.update(
            strict_similarity=strict.similarity,
            strict_milestone_similarity=strict.milestone_similarity,
            minefield_similarity=strict.minefield_similarity,
            turn_count=strict.turn_count,
            schema_route=route,
            exception=None,
        )
        if args.rescore:
            try:
                matcher, dropped = strip_phrasing(scenario.evaluation.milestone_matcher)
                custom = Evaluation(
                    milestone_matcher=matcher,
                    minefield_matcher=scenario.evaluation.minefield_matcher,
                ).evaluate(
                    execution_context=result.ending_context,
                    max_turn_count=scenario.max_messages,
                )
                record.update(
                    custom_similarity=custom.similarity, removed_milestones=dropped
                )
            except Exception as exc:
                record["custom_error"] = str(exc)
    except Exception as exc:
        record.update(
            similarity=0.0,
            milestone_similarity=0.0,
            minefield_similarity=1.0,
            turn_count=scenario.max_messages,
            exception=f"{type(exc).__name__}: {exc}",
        )
        (output_directory / "trajectories" / name).mkdir(parents=True, exist_ok=True)
        (output_directory / "trajectories" / name / "traceback.txt").write_text(
            traceback.format_exc()
        )
    finally:
        for role in roles.values():
            role.teardown()

    tokens = TOKEN_LEDGER.get(
        name,
        {"fresh_input": 0, "cached_input": 0, "output": 0, "calls": 0, "by_role": {}},
    )
    fresh = tokens["fresh_input"]
    cached = tokens["cached_input"]
    output = tokens["output"]
    total_input = fresh + cached
    record.update(
        success=int(record.get("strict_similarity") == 1.0),
        wall_time_s=round(time.time() - start, 1),
        fresh_input_tokens=fresh,
        cached_input_tokens=cached,
        output_tokens=output,
        agent_llm_calls=tokens["calls"],
        by_role=tokens["by_role"],
        token_per_ep=total_input + output,
        etu_per_ep=fresh + CACHED_INPUT_DISCOUNT * cached + output,
        cache_pct=(cached / total_input) if total_input else 0.0,
        user_sim_tokens=user.token_usage,
    )
    return record
