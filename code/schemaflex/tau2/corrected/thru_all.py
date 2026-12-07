"""THRU generalized to every telecom family, over the retired 4-tier ranking.

L-THRU holds the mms goal retest below pending informative diagnostics. This
wrapper applies the same rule to the other families: when a repair has already run,
a tier-3 closer (goal-core retest) yields to any still-pending, informative,
non-repair diagnostic. The admissible set and the pruning logic are untouched.

THRU is a property of the tier ranking, so this builds on
`scheduler_ablation.SchedulerAblationAgent._tier_priority` rather than on the
runtime, which now selects in schema order. Under schema order the hold is
structural -- a family's diagnostics precede its closer in
`base_subtask_sequence` -- so there is no tier-3 starvation left for THRU to undo.
"""
from schemaflex.tau2.corrected import schema_user_agent as runtime
from schemaflex.tau2.corrected.scheduler_ablation import SchedulerAblationAgent


class ThruAllAgent(SchedulerAblationAgent):
    def _priority(self, state, idx, needed, subtask):
        tier, order = self._tier_priority(state, idx, needed, subtask)
        if tier != 3 or not runtime._THRU_ON:
            return (tier, order)
        goal_core = idx["goal_fields"] - {"resolved"}
        measured = any(state.task_state.get(f) is not None for f in goal_core)
        if not (runtime._THRU_V1 or measured):
            return (tier, order)
        if self._diag_pending(state, idx, needed):
            return (2, order)
        return (tier, order)


def create_thru_all_agent(tools, domain_policy, **kwargs):
    return ThruAllAgent(
        tools=tools,
        domain_policy=domain_policy,
        llm=kwargs.get("llm"),
        llm_args=kwargs.get("llm_args"),
        task=kwargs.get("task"),
    )
