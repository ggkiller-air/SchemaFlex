"""Execute official scenarios, retaining the native score independently of any rescore."""

import copy
import json
import os
import random
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from tool_sandbox.common.tool_discovery import ToolBackend
from tool_sandbox.scenarios import named_scenarios
from tool_sandbox.scenarios.multiple_tool_call_scenarios import (
    named_multiple_tool_call_scenarios,
)
from tool_sandbox.scenarios.multiple_user_turn_scenarios import (
    named_multiple_user_turn_scenarios,
)
from eval_schemaflex import run_episode
from schemaflex.toolsandbox.schema_single_agent import load_specs

ROOT = Path(os.environ["SF_ROOT"])
paper = json.loads((ROOT / "configs/tasksets/paper54_scenarios.json").read_text())
multi = set(paper["multi_user_turn"])
RAPID = {
    "search_lat_lon",
    "search_location_around_lat_lon",
    "search_weather_around_lat_lon",
    "search_stock",
    "convert_currency",
}


@lru_cache(None)
def collection():
    random.seed(int(os.environ["SF_SEED"]))
    if os.environ["SF_SUITE"] == "paper":
        selected = {}
        for factory, key in [
            (named_multiple_tool_call_scenarios, "single_user"),
            (named_multiple_user_turn_scenarios, "multi_user_turn"),
        ]:
            pool = factory(preferred_tool_backend=ToolBackend.DEFAULT)
            selected.update((name, pool[name]) for name in paper[key])
        return selected
    return named_scenarios(preferred_tool_backend=ToolBackend.DEFAULT)


def check(domain, ids):
    pool = collection()
    assert set(ids) <= set(pool)
    if os.environ["SF_SUITE"] == "full" and len(ids) == 1032:
        assert set(ids) == set(pool)
    specs, _ = load_specs()
    missing = sum(k.endswith("_tool_name_scrambled") or not any(k.startswith(x) for x in specs) for k in ids)
    print("Tasks using the generated visible-tools family:", missing)
    print(
        "Tasks offering RapidAPI tools:",
        sum(
            bool(RAPID.intersection(pool[k].starting_context.get_available_tools(scrambling_allowed=False)))
            for k in ids
        ),
    )
    return len(ids)


def run(a, domain, key, out, remote):
    scenario = copy.deepcopy(collection()[key])
    dialog = key in multi or "_multiple_user_turn" in key
    method = {
        "schemaflex": "dialog" if dialog else "schema",
        "react": "react",
        "hiagent": "hiagent",
        "lightwm-ablation": "lightwm_dialog" if dialog else "lightwm",
    }[a.method]
    args = SimpleNamespace(
        model=a.model,
        base_url=a.base_url,
        user_model=a.user_model,
        user_url=a.user_url,
        user_timeout=a.user_timeout,
        agent=method,
        max_user_replies=5 if dialog else 3,
        rescore=a.suite == "paper",
    )
    record = run_episode(key, scenario, out, args)
    if record.get("exception"):
        raise RuntimeError(record["exception"])
    return dict(
        reward=float(record["strict_similarity"] == 1.0),
        metrics=record,
        schema_route=record["schema_route"],
    )
