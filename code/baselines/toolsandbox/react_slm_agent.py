# For licensing see accompanying LICENSE file.
"""ReAct baseline agent for the local SLM (no schema).

The counterpart of MySLMAgent (tool_sandbox/roles/schema_single_agent.py): the
same local vLLM endpoint and the same prompted-JSON tool-call protocol (the
server has no native tool-call parser), but NO schema guidance — the model sees
the full tool list plus the raw conversation history and freely decides, turn
by turn, whether to call a tool or answer the user. This is the
"SLM-ReAct (Baseline)" row of the report.

Wire protocol per turn (one JSON object only):
  {"tool_name": "<name>", "arguments": {...}}   -> call a tool
  {"answer": "<final reply to the user>"}       -> reply to the user
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional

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
from schemaflex.toolsandbox.schema_single_agent import (
    _extract_json,
    _record_usage,
    _strip_think,
    make_local_client,
    sanitize_openai_schema,
)

_SYSTEM = """You are a helpful personal assistant. You can use the tools below to fulfil the \
user's request. Think step by step, but your reply must be ONE JSON object and nothing else:
- To call a tool:   {{"tool_name": "<tool name>", "arguments": {{...}}}}
- To reply to the user (only when the task is fully done or impossible): {{"answer": "<one short sentence>"}}

Rules:
- Call ONE tool at a time and wait for its result before deciding the next step.
- Use only the tools listed. Match every argument's name and type to its JSON schema exactly.
- Never invent values: look them up with the search tools first.
- Do not ask the user for information you can obtain with a tool.
- No markdown, no prose outside the JSON object.

Available tools:
{tools}"""


class ReActSLMAgent(BaseRole):
    """Schema-free ReAct baseline on the local vLLM endpoint."""

    role_type: RoleType = RoleType.AGENT

    def __init__(
        self,
        model_name: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> None:
        import os

        self.model_name = model_name or os.environ.get("SLM_MODEL_NAME", "qwen3-8b")
        self.client = make_local_client(
            base_url=base_url or os.environ.get("SLM_BASE_URL", "http://localhost:9000/v1"),
            api_key=api_key or os.environ.get("SLM_API_KEY", "EMPTY"),
        )
        # Set by the eval entry point; used only for the token ledger.
        self.scenario_name: str = ""

    @retry(wait=wait_random_exponential(multiplier=1, max=20), stop=stop_after_attempt(3))
    def _completion(self, messages: list[dict]) -> Any:
        extra_body = {}
        if "qwen" in self.model_name.lower():
            extra_body["chat_template_kwargs"] = {"enable_thinking": False}
        return self.client.chat.completions.create(
            model=self.model_name,
            messages=messages,
            temperature=0.0,
            max_tokens=1024,
            extra_body=extra_body or None,
        )

    def _tools_json(self) -> str:
        schemas = [
            sanitize_openai_schema(convert_to_openai_tool(tool, name))
            for name, tool in self.get_available_tools().items()
        ]
        return json.dumps(schemas, ensure_ascii=False)

    def _llm_history(self, messages: list[Message]) -> list[dict]:
        """Rebuild the chat history for the LLM from the sandbox message log."""
        history: list[dict] = [
            {"role": "system", "content": _SYSTEM.format(tools=self._tools_json())}
        ]
        for m in messages:
            if m.sender == RoleType.USER and m.recipient == RoleType.AGENT:
                history.append({"role": "user", "content": m.content or ""})
            elif m.sender == RoleType.AGENT and m.recipient == RoleType.USER:
                history.append(
                    {"role": "assistant", "content": json.dumps({"answer": m.content or ""})}
                )
            elif m.sender == RoleType.AGENT and m.recipient == RoleType.EXECUTION_ENVIRONMENT:
                call = {
                    "tool_name": m.openai_function_name,
                    "arguments": self._args_from_code(m.content or ""),
                }
                history.append({"role": "assistant", "content": json.dumps(call)})
            elif m.sender == RoleType.EXECUTION_ENVIRONMENT and m.recipient == RoleType.AGENT:
                history.append(
                    {"role": "user", "content": f"TOOL RESULT:\n{m.content or ''}"}
                )
        return history

    @staticmethod
    def _args_from_code(code: str) -> dict:
        """Recover the arguments dict from the generated python code message."""
        import ast

        for line in code.splitlines():
            if "_parameters = " in line:
                try:
                    value = ast.literal_eval(line.split("_parameters = ", 1)[1])
                    return value if isinstance(value, dict) else {}
                except Exception:
                    return {}
        return {}

    def _tool_call_message(self, tool_name: str, arguments: dict) -> Message:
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

    def respond(self, ending_index: Optional[int] = None) -> None:
        messages = self.get_messages(ending_index=ending_index)
        self.messages_validation(messages=messages)
        messages = self.filter_messages(messages=messages)
        if messages[-1].sender == RoleType.SYSTEM:
            return

        history = self._llm_history(messages)
        text = ""
        obj: Optional[dict] = None
        for _ in range(3):
            response = self._completion(history)
            _record_usage(self.scenario_name or "default", "react", response)
            text = _strip_think(response.choices[0].message.content or "")
            obj = _extract_json(text)
            if obj is not None:
                break
            history = history + [
                {"role": "assistant", "content": text},
                {
                    "role": "user",
                    "content": "That was not valid. Return ONLY one JSON object: "
                    '{"tool_name": ..., "arguments": {...}} or {"answer": "..."}.',
                },
            ]

        available = self.get_available_tools()
        if isinstance(obj, dict):
            tool_name = obj.get("tool_name") or obj.get("name") or obj.get("tool")
            if tool_name in available:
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

        # Unparseable output: surface the raw text so the episode can terminate.
        self.add_messages(
            [
                Message(
                    sender=self.role_type,
                    recipient=RoleType.USER,
                    content=text or "I could not complete the request.",
                )
            ]
        )
