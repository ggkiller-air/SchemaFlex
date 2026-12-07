"""Register external agents through the benchmark registry. Leave the evaluator intact."""

import json
import os
from functools import lru_cache
from tau2.registry import registry
from tau2.runner.helpers import get_tasks
from tau2.run import run_task
from tau2.user.user_simulator import DummyUser
from schemaflex.tau2.schema_user_agent import create_schema_user_agent
from schemaflex.tau2.schema_agent import (
    create_schema_solo_agent,
    create_llm_solo_agent_sanitized,
)
from baselines.tau2.llm_react_agent import create_llm_react_agent
from baselines.tau2.llm_hiagent import create_llm_hiagent


class CompatibleDummy(DummyUser):
    def __init__(self, **kwargs):
        super().__init__()


registry.register_user(CompatibleDummy, "sf_dummy")
for name, factory in [
    ("schemaflex", create_schema_user_agent),
    ("react", create_llm_react_agent),
    ("hiagent", create_llm_hiagent),
    ("schemaflex_solo", create_schema_solo_agent),
    ("direct_solo", create_llm_solo_agent_sanitized),
]:
    registry.register_agent_factory(
        factory, "sf_" + name, metadata={"solo_mode": name.endswith("_solo")}
    )


@lru_cache(None)
def load(domain):
    return {t.id: t for t in get_tasks(domain, task_split_name=None)}


def check(domain, ids):
    assert set(ids) <= set(load(domain)), domain
    from tau2.runner.build import build_environment, build_agent

    env = build_environment(domain, solo_mode=False)
    for method in ("schemaflex", "react", "hiagent"):
        build_agent(
            "sf_" + method,
            env,
            llm="openai/check",
            llm_args={},
            task=load(domain)[ids[0]],
            solo_mode=False,
        )
    return len(ids)


def run(a, domain, key, out, remote):
    for var, filename in [
        ("STATE_LOG", "states.jsonl"),
        ("TOKEN_LOG", "tokens.json"),
        ("TOKEN_TRACE", "token-trace.jsonl"),
    ]:
        os.environ["SCHEMAFLEX_" + var] = str(out / filename)
    mode = "_solo" if a.solo else ""
    agent = (
        "llm_agent" if a.method == "direct" and not a.solo else "sf_" + a.method + mode
    )

    def endpoint(base, token):
        return dict(
            api_base=base,
            api_key=token,
            temperature=0,
            timeout=a.timeout,
            max_tokens=a.max_tokens,
            num_retries=0,
        )

    if a.method == "lightwm-ablation":
        from baselines.tau2.schema_user_lightwm_agent import create_schema_user_lightwm_agent

        agent = "sf_lightwm"
        if agent not in registry.get_info().agents:
            registry.register_agent_factory(create_schema_user_lightwm_agent, agent)
    if a.scheduler:
        from schemaflex.tau2.corrected.scheduler_ablation import (
            create_scheduler_ablation_agent,
        )
        from schemaflex.tau2.corrected.schema_order import create_schema_order_agent

        agent = "sf_scheduler"
        if agent not in registry.get_info().agents:
            registry.register_agent_factory(
                create_schema_order_agent
                if a.scheduler == "schema_order"
                else create_scheduler_ablation_agent,
                agent,
            )
    sim = run_task(
        domain=domain,
        task=load(domain)[key],
        agent=agent,
        user="sf_dummy" if a.solo else "user_simulator",
        llm_agent="openai/" + a.model,
        llm_user="openai/" + a.user_model,
        llm_args_agent=endpoint(a.base_url, os.environ.get("SLM_API_KEY", "EMPTY")),
        llm_args_user=endpoint(
            a.user_url,
            os.environ.get("USER_API_KEY", os.environ.get("SLM_API_KEY", "EMPTY")),
        ),
        seed=a.seed,
        max_steps=a.max_steps,
        solo_mode=a.solo,
        verbose_logs=False,
    )
    data = json.loads(sim.model_dump_json())
    if "infrastructure_error" in str(data["termination_reason"]).lower():
        raise RuntimeError(
            "tau2 infrastructure error. Check endpoint and tool calling."
        )
    if sim.reward_info is None:
        raise RuntimeError("No tau2 reward")
    return dict(
        reward=float(sim.reward_info.reward),
        termination=data["termination_reason"],
        trace=data["messages"],
        metrics=data["reward_info"],
    )
