"""Schema-order selection with all dependency-based skipping disabled."""
from schemaflex.tau2.corrected.scheduler_ablation import SchedulerAblationAgent, create_scheduler_ablation_agent
from schemaflex.tau2.corrected import schema_user_agent as runtime


class SchemaOrderAgent(SchedulerAblationAgent):
    """Keep shared execution safeguards; never abandon a diagnostic via needed-set."""

    def _replan_offchain(self, state, subtask):
        return False


def create_schema_order_agent(tools, domain_policy, **kwargs):
    """Build the schema-order control without changing common execution logic."""
    if not runtime._REPLAN_ON:
        raise RuntimeError("The common selector must remain enabled")
    return SchemaOrderAgent(tools=tools, domain_policy=domain_policy,
                            llm=kwargs.get("llm"), llm_args=kwargs.get("llm_args"),
                            task=kwargs.get("task"))
