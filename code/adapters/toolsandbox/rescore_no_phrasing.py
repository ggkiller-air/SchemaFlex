#!/usr/bin/env python3
"""Re-score saved eval trajectories with final-answer phrasing milestones removed.

A milestone counts as "phrasing" when any of its snapshot constraints targets a
SANDBOX row with sender=AGENT, recipient=USER and a content expectation — i.e.
it checks the wording of the agent's natural-language reply. Those milestones
are dropped (DAG edges contracted around them) and the saved execution context
is re-evaluated, so no model calls are needed.

Usage: python rescore_no_phrasing.py --run /tmp/eval_schemaflex_multiuser
"""

from __future__ import annotations

import argparse
import json
from copy import deepcopy
from pathlib import Path

import networkx

from tool_sandbox.common.evaluation import Evaluation, MilestoneMatcher
from tool_sandbox.common.execution_context import ExecutionContext
from tool_sandbox.common.tool_discovery import ToolBackend
from tool_sandbox.scenarios.multiple_user_turn_scenarios import (
    named_multiple_user_turn_scenarios,
)


def is_phrasing_milestone(milestone) -> bool:
    for constraint in milestone.snapshot_constraints:
        df = constraint.target_dataframe
        if df is None:
            continue
        try:
            rows = df.to_dicts()
        except Exception:
            continue
        for row in rows:
            if (
                str(row.get("sender")) in ("AGENT", "RoleType.AGENT")
                and str(row.get("recipient")) in ("USER", "RoleType.USER")
                and row.get("content")
            ):
                return True
    return False


def strip_phrasing(matcher: MilestoneMatcher) -> tuple[MilestoneMatcher, list[int]]:
    dropped = [
        i for i, m in enumerate(matcher.milestones) if is_phrasing_milestone(m)
    ]
    if not dropped:
        return matcher, dropped
    # Contract dropped nodes out of the DAG: predecessors -> successors.
    dag = matcher.milestone_dag.copy()
    for node in dropped:
        preds, succs = list(dag.predecessors(node)), list(dag.successors(node))
        dag.remove_node(node)
        dag.add_edges_from((p, s) for p in preds for s in succs)
    keep = [i for i in range(len(matcher.milestones)) if i not in dropped]
    remap = {old: new for new, old in enumerate(keep)}
    milestones = []
    for i in keep:
        milestone = deepcopy(matcher.milestones[i])
        for constraint in milestone.snapshot_constraints:
            ref = constraint.reference_milestone_node_index
            if ref is None:
                continue
            # Walk back through dropped references to the nearest kept ancestor.
            while ref in dropped:
                preds = list(matcher.milestone_dag.predecessors(ref))
                ref = preds[0] if preds else None
                if ref is None:
                    break
            constraint.reference_milestone_node_index = (
                remap[ref] if ref is not None else None
            )
        milestones.append(milestone)
    edge_list = [(remap[u], remap[v]) for u, v in dag.edges]
    if len(milestones) > 1 and not edge_list:
        # MilestoneMatcher would rebuild a linked list from None, but an empty
        # explicit list means networkx.DiGraph(()) drops the nodes; keep the
        # default chain instead.
        edge_list = None
    new_matcher = MilestoneMatcher(milestones=milestones, edge_list=edge_list)
    # networkx.DiGraph(edge_list) drops nodes that lost their only edge to a
    # removed milestone; re-add them so they still participate in matching.
    # (Safe after guardrail construction: an isolated node has no predecessors
    # or references, so no guardrails would have been added for it.)
    new_matcher.milestone_dag.add_nodes_from(range(len(milestones)))
    return new_matcher, dropped


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, help="eval output directory")
    args = parser.parse_args()

    scenarios = named_multiple_user_turn_scenarios(
        preferred_tool_backend=ToolBackend.DEFAULT
    )
    run = Path(args.run)
    records = []
    for traj in sorted((run / "trajectories").iterdir()):
        name = traj.name
        if name not in scenarios:
            print(f"skip {name}: not a multi-user scenario")
            continue
        scenario = scenarios[name]
        context = ExecutionContext.from_dict(
            json.loads((traj / "execution_context.json").read_text())
        )
        matcher, dropped = strip_phrasing(scenario.evaluation.milestone_matcher)
        evaluation = Evaluation(
            milestone_matcher=matcher,
            minefield_matcher=scenario.evaluation.minefield_matcher,
        )
        result = evaluation.evaluate(
            execution_context=context, max_turn_count=scenario.max_messages
        )
        original = scenario.evaluation.evaluate(
            execution_context=context, max_turn_count=scenario.max_messages
        )
        records.append(
            {
                "name": name,
                "dropped_milestones": dropped,
                "n_milestones": len(scenario.evaluation.milestone_matcher.milestones),
                "sim_strict": original.similarity,
                "sim_no_phrasing": result.similarity,
                "success_strict": int(original.similarity == 1.0),
                "success_no_phrasing": int(result.similarity == 1.0),
            }
        )

    n = len(records)
    print(f"\n{'scenario':<70} strict  no-phrasing  dropped/total")
    for r in records:
        print(
            f"{r['name']:<70} {r['sim_strict']:.2f}    {r['sim_no_phrasing']:.2f}"
            f"         {len(r['dropped_milestones'])}/{r['n_milestones']}"
        )
    sr_strict = sum(r["success_strict"] for r in records) / n
    sr_np = sum(r["success_no_phrasing"] for r in records) / n
    avg_np = sum(r["sim_no_phrasing"] for r in records) / n
    print(f"\nn={n}  SR strict={sr_strict:.2f}  SR no-phrasing={sr_np:.2f}  avg sim no-phrasing={avg_np:.3f}")
    out = run / "rescore_no_phrasing.json"
    out.write_text(json.dumps(records, indent=2))
    print(f"written to {out}")


if __name__ == "__main__":
    main()
