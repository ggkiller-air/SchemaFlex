"""Register external agents through the benchmark registry. Leave the evaluator intact."""

import json
import os
from collections import Counter
from functools import lru_cache
from tau2.registry import registry
from tau2.runner.helpers import get_tasks
from tau2.runner.build import build_orchestrator
from tau2.data_model.simulation import SimulationRun, TextRunConfig
from tau2.data_model.tasks import RewardType
from tau2.config import DEFAULT_LLM_NL_ASSERTIONS, DEFAULT_LLM_NL_ASSERTIONS_ARGS
from tau2.evaluator import evaluator_nl_assertions
from tau2.evaluator.evaluator import EvaluationType, evaluate_simulation
from tau2.user.user_simulator import DummyUser
from schemaflex.tau2.schema_user_agent import create_schema_user_agent
from schemaflex.tau2.schema_agent import (
    create_schema_solo_agent,
    create_llm_solo_agent_sanitized,
)
from baselines.tau2.llm_react_agent import create_llm_react_agent
from baselines.tau2.llm_hiagent import create_llm_hiagent
from schemaflex.tau2.eca_agent import create_eca_agent


class CompatibleDummy(DummyUser):
    def __init__(self, **kwargs):
        super().__init__()


registry.register_user(CompatibleDummy, "sf_dummy")
for name, factory in [
    ("eca", create_eca_agent),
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


def scheduler_factory(policy):
    from schemaflex.tau2.corrected.scheduler_ablation import create_scheduler_ablation_agent
    from schemaflex.tau2.corrected.schema_order import create_schema_order_agent

    name = "sf_scheduler_" + policy
    if name not in registry.get_info().agents:
        factory = create_schema_order_agent if policy == "schema_order" else create_scheduler_ablation_agent
        registry.register_agent_factory(factory, name)
    return name


def check(domain, ids, scheduler=None, method=None, model="check"):
    assert set(ids) <= set(load(domain)), domain
    from tau2.runner.build import build_environment, build_agent

    env = build_environment(domain, solo_mode=False)
    for method in (("eca",) if method == "eca" else ("schemaflex", "react", "hiagent")):
        build_agent(
            scheduler_factory(scheduler) if scheduler and domain == "telecom" and method == "schemaflex" else "sf_" + method,
            env,
            llm="openai/" + model,
            llm_args={},
            task=load(domain)[ids[0]],
            solo_mode=False,
        )
    return len(ids)


def score_dialogue(sim, task, domain, solo, judge_model):
    criteria = task.evaluation_criteria
    needs_judge = (
        sim.termination_reason.value in ("agent_stop", "user_stop")
        and criteria is not None
        and criteria.nl_assertions
        and RewardType.NL_ASSERTION in criteria.reward_basis
    )
    if needs_judge:
        args = dict(DEFAULT_LLM_NL_ASSERTIONS_ARGS)
        if judge_model != DEFAULT_LLM_NL_ASSERTIONS or os.getenv("TAU2_JUDGE_BASE_URL"):
            args.update(
                api_base=os.environ["TAU2_JUDGE_BASE_URL"],
                api_key=os.environ["TAU2_JUDGE_API_KEY"],
                num_retries=0,
            )
        elif not os.getenv("OPENAI_API_KEY"):
            raise RuntimeError("Dialogue saved. Configure OPENAI_API_KEY to run the upstream judge.")
        # Each runner process uses one judge model for its whole manifest.
        evaluator_nl_assertions.DEFAULT_LLM_NL_ASSERTIONS = judge_model
        evaluator_nl_assertions.DEFAULT_LLM_NL_ASSERTIONS_ARGS = args
    reward = evaluate_simulation(sim, task, EvaluationType.ALL, solo, domain)
    if needs_judge:
        graded = Counter(check.nl_assertion for check in (reward.nl_assertions or []))
        if graded != Counter(criteria.nl_assertions):
            raise ValueError("Judge response did not grade each expected assertion. Dialogue saved.")
        reward.info = {**(reward.info or {}), "nl_judge_model": judge_model}
    return reward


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
    if a.scheduler and domain == "telecom":
        agent = scheduler_factory(a.scheduler)
    task = load(domain)[key]
    config = TextRunConfig(
        domain=domain, agent=agent, user="sf_dummy" if a.solo else "user_simulator",
        llm_agent="openai/" + a.model,
        llm_user=("deepseek/" if a.user_model.startswith("deepseek-") else "openai/") + a.user_model,
        llm_args_agent=endpoint(a.base_url, os.environ.get("SLM_API_KEY", "EMPTY")),
        llm_args_user=dict(api_base=a.user_url, api_key=os.getenv("USER_API_KEY"),
                           temperature=0, timeout=a.user_timeout),
        seed=a.seed, max_steps=a.max_steps, solo_mode=a.solo,
    )
    # Persist the completed dialogue before calling the independent evaluator so an
    # unavailable judge can be retried without purchasing a second conversation.
    checkpoint = out / "simulation.json"
    if checkpoint.exists():
        sim = SimulationRun.model_validate_json(checkpoint.read_text())
    else:
        if a.method == "eca":
            # A dialogue retry starts at turn one. Keep evidence from prior attempts separately.
            state_log = out / "states.jsonl"
            if state_log.exists():
                attempt = len(list(out.glob("states-incomplete-*.jsonl"))) + 1
                state_log.replace(out / f"states-incomplete-{attempt}.jsonl")
        orchestrator = build_orchestrator(config, task, seed=a.seed)
        sim = orchestrator.run()
        if sim.termination_reason.value == "infrastructure_error":
            raise RuntimeError("tau2 infrastructure error. Check endpoint and tool calling.")
        sim.policy = orchestrator.environment.get_policy()
        pending = checkpoint.with_suffix(".tmp")
        pending.write_text(sim.model_dump_json())
        pending.replace(checkpoint)

    sim.reward_info = score_dialogue(sim, task, domain, a.solo, a.judge_model)
    data = json.loads(sim.model_dump_json())
    if sim.reward_info is None:
        raise RuntimeError("No tau2 reward")
    return dict(
        reward=float(sim.reward_info.reward),
        termination=data["termination_reason"],
        trace=data["messages"],
        metrics=data["reward_info"],
    )
