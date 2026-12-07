"""Ranking-only ablation over the frozen runtime's unchanged admissible set.

`base` is the shipped default and delegates to the runtime, so the ablation's base
arm is the released agent by construction. `full` is the retired 4-tier ranking,
which lives here now that the runtime selects in schema order; it is kept so the
scheduler table stays reproducible. The runtime keeps its original sticky execution
and all shared state/reply/provenance controls. No new candidate filter is installed
by this experiment wrapper.
"""
import os
from schemaflex.tau2.corrected import schema_user_agent as runtime


class SchedulerAblationAgent(runtime.SchemaUserAgent):
    def _tier_priority(self, state, idx, needed, subtask):
        """The retired runtime ranking, kept here as the `full` arm.

        4 tiers (high→low), tie-broken by original positional order (stable, so
        ON==OFF absent a higher tier):
          4  eligible REPAIR — apply the fix first.
          3  retest/verify producing the family GOAL-CORE field, AND a repair has run
             (the A1 close: confirm & set resolved with the right check).
          2  informative on-chain diagnostic, or a post-repair retest that only
             produces `resolved` (not the goal-core field).
          1  off-chain, already-informed, OR a premature retest (no repair done yet)."""
        t = subtask["subtask_type"]
        prod = idx["produces"][t]
        goal_core = idx["goal_fields"] - {"resolved"}  # the family's success field(s)
        if idx["is_repair"][t]:
            tier = 4  # eligible repair (candidate set is already when-filtered)
        elif "resolved" in prod:  # pure retest/verify — the CLOSER (produces resolved).
            # NOTE: key on `resolved`, NOT `prod & goal_fields` — a diagnostic like
            # DIAGNOSE_DATA also produces a goal field (speed_test) but is not a closer.
            if not self._any_repair_done(state, idx):
                tier = 1  # premature: nothing fixed yet to confirm
            elif prod & goal_core:
                if runtime._DIAG_ON and self._retest_exhausted(state, idx, needed):
                    tier = 1  # already retested & still failing → yield to pending diagnostics
                elif (runtime._THRU_ON and state.family == "mms"
                      and (runtime._THRU_V1
                           or any(state.task_state.get(f) is not None for f in goal_core))
                      and self._diag_pending(state, idx, needed)):
                    # L-THRU: batch the AND-gate retest BELOW diagnostics until the fault
                    # frontier is explored. v2 requires one measured failure first (so a
                    # single-fault mms still closes eagerly); v1 fires unconditionally.
                    tier = 2
                else:
                    tier = 3  # the right closer for THIS family
            else:
                tier = 2  # a retest that can't confirm the family goal
        elif self._informative(state, idx, needed, subtask):
            tier = 2
        else:
            tier = 1
        return (tier, -idx["order"][subtask["name"]])

    def _priority(self, state, idx, needed, subtask):
        policy = os.environ["SCHEMAFLEX_SCHEDULER_POLICY"]
        if policy == "full":
            return self._tier_priority(state, idx, needed, subtask)
        if policy == "base":
            # The runtime now selects in schema order, so the base arm is the shipped
            # default: first guard-eligible, by first actual schema position even when
            # an identical named subtask appears twice.
            return super()._priority(state, idx, needed, subtask)
        if policy == "fixed":
            kind = subtask["subtask_type"]
            tier = 4 if idx["is_repair"][kind] else (
                3 if "resolved" in idx["produces"][kind] else 2
            )
            return (tier, -idx["order"][subtask["name"]])
        raise ValueError(f"Unknown scheduler policy: {policy}")


def create_scheduler_ablation_agent(tools, domain_policy, **kwargs):
    if not runtime._REPLAN_ON:
        raise RuntimeError("Ranking ablation requires SCHEMAFLEX_REPLAN=1 in every arm")
    return SchedulerAblationAgent(
        tools=tools, domain_policy=domain_policy,
        llm=kwargs.get("llm"), llm_args=kwargs.get("llm_args"),
        task=kwargs.get("task"),
    )
