"""JSON-action ReAct and HiAgent adapters with a common visible tool set."""

import json
import re
from env.task import task_initializer
from baselines.sopbench.hiagent_agent import HiAgentMemory, CONTROLLER_PROMPT, SUMMARIZER_PROMPT, _render


def run_baseline(domain, task, setup, a, remote, customer):
    system, user_info, info, _ = task_initializer(
        domain, task, *setup, None, "prompt", False, "structured"
    )
    allowed = {x.get("function", x)["name"] for x in info["tools"]}
    prompt = (
        info["instructions"]
        + "\nAvailable tools: "
        + json.dumps(info["tools"])
        + (
            '\nReason about the next action and return a JSON object {"name":"tool name","arguments":{}}. '
            'To ask the customer for missing details return {"question":"your question"}. '
            'To finish return {"answer":"final response"}.'
        )
    )
    trace = [{"sender": "user", "content": customer.open(user_info)}]
    memory = HiAgentMemory()
    events = []
    for step in range(a.max_steps):
        if a.method == "hiagent":
            memory.sync(trace)
            control = remote.text(
                [
                    dict(role="system", content=CONTROLLER_PROMPT),
                    dict(role="user", content=memory.working_text()),
                ]
            )
            goal = re.search(r"Subgoal:\s*([^\n]+)", control)
            if goal:
                memory.open_segment(
                    goal[1],
                    lambda seg: remote.text(
                        [
                            dict(role="system", content=SUMMARIZER_PROMPT),
                            dict(
                                role="user",
                                content="\n".join(_render(seg["messages"]))
                                + "\nSubgoal: "
                                + seg["subgoal"],
                            ),
                        ]
                    ),
                )
            window = memory.window()
            events.append(control)
            if memory.segments:
                window.append(
                    {
                        "content": "Current subgoal: "
                        + memory.segments[-1]["subgoal"]
                        + '. To retrieve an earlier subgoal, use {"retrieve":1} (use its number).'
                    }
                )
        else:
            window = trace
        text = remote.text(
            [
                dict(role="system", content=prompt),
                dict(role="user", content=json.dumps(window, default=str)),
            ]
        )
        try:
            obj = json.loads(text[text.index("{") : text.rindex("}") + 1])
            if not isinstance(obj, dict):
                raise ValueError
        except (ValueError, TypeError):
            trace.append({"sender": domain + " assistant", "content": text})
            continue
        if "question" in obj:
            question = str(obj["question"])
            trace.append(dict(sender=domain + " assistant", content=question))
            trace.append(dict(sender="user", content=customer.reply(question)))
            continue
        if "answer" in obj:
            trace.append(
                {"sender": domain + " assistant", "content": str(obj["answer"])}
            )
            break
        if a.method == "hiagent" and "retrieve" in obj and memory.retrieve_budget > 0:
            if obj["retrieve"] in [s["id"] for s in memory.segments[:-1]]:
                memory.retrieved.add(obj["retrieve"])
                memory.retrieve_budget -= 1
                continue
        name, params = obj.get("name"), obj.get("arguments", {})
        if (
            not isinstance(name, str)
            or name not in allowed
            or not isinstance(params, dict)
        ):
            trace.append(
                {
                    "sender": domain + " assistant",
                    "content": "Invalid tool call: " + text,
                }
            )
            continue
        try:
            result = getattr(system, name)(**params)
        except Exception as exc:
            result = "ERROR: " + str(exc)
        trace.append(
            dict(
                sender=domain + " assistant",
                content="",
                tool_calls=[
                    dict(
                        id=f"call_{step}",
                        function=dict(name=name, arguments=repr(params)),
                    )
                ],
            )
        )
        trace.append(dict(role="tool", tool_name=name, content=str(result)))
    return trace, system.evaluation_get_database(), dict(controller=events)
