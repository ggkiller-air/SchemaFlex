"""Use SOPBench's task construction and directed graph evaluator in place."""

import ast
import json
import os
from functools import lru_cache
from pathlib import Path

from schemaflex.sopbench import schemaflex_agent as sf
from env.evaluator import evaluator_function_directed_graph


@lru_cache(None)
def load(domain):
    raw = json.loads(
        (
            Path(os.environ["SOPBENCH_ROOT"]) / "data" / f"{domain}_tasks.json"
        ).read_text()
    )
    tasks = {
        f"{goal}/{i}": dict(t, user_goal=goal)
        for goal, group in raw.items()
        for i, t in enumerate(group)
    }
    setup = sf.task_default_dep_full(
        domain, "full", "structured", dependency_verb_dep_orig=True
    )
    defaults = sf.domain_keys[
        domain + "_strict"
    ]().evaluation_get_dependency_parameters()
    return tasks, setup, sf.Controller(domain, defaults, dep_innate_full=setup[0])


def parse(value):
    try:
        return ast.literal_eval(value)
    except (SyntaxError, ValueError, TypeError):
        return value


def evaluate(domain, task, messages, database):
    calls = []
    for m, reply in zip(messages, messages[1:]):
        if m.get("tool_calls"):
            calls.append(
                dict(
                    tool_name=reply["tool_name"],
                    arguments=parse(m["tool_calls"][0]["function"]["arguments"]),
                    content=parse(reply["content"]),
                )
            )
    return evaluator_function_directed_graph(
        domain_str=domain,
        task=task,
        log_msg_fcall=messages,
        func_calls=calls,
        results={"final_database": database},
        default_constraint_option="full",
    )


def check(domain, ids):
    tasks, setup, ctrl = load(domain)
    assert set(ids) <= set(tasks)
    for key in ids:
        t = tasks[key]
        system, _, info, _ = sf.task_initializer(
            domain, t, *setup, None, "prompt", False, "structured"
        )
        assert info["tools"] and info["instructions"]
    return len(ids)


class Customer:
    def __init__(self, remote):
        self.remote = remote

    def open(self, user_info):
        self.messages = [dict(role="system", content=user_info["instructions"])]
        return self.reply("Hi, how can I assist you today?")

    def reply(self, question):
        self.messages.append(dict(role="user", content=question))
        answer = self.remote.text(self.messages)
        self.messages.append(dict(role="assistant", content=answer))
        return answer


def run(a, domain, key, out, remote):
    tasks, setup, ctrl = load(domain)
    task = tasks[key]
    customer = Customer(remote.user)
    if a.method == "schemaflex":
        extractor = sf.Extractor(remote)
        messages, db, details = sf.run_task(
            domain,
            task,
            ctrl,
            extractor,
            *setup,
            None,
            legacy=a.protocol == "legacy",
            max_steps=a.max_steps,
            customer=customer,
        )
    else:
        from baselines.sopbench.baseline import run_baseline

        messages, db, details = run_baseline(domain, task, setup, a, remote, customer)
    score = evaluate(domain, task, messages, db)
    return dict(
        reward=float(score["success"]),
        metrics=score,
        trace=messages,
        details=details,
        usage=remote.usage,
        customer_usage=remote.user.usage,
    )
