"""ALFWorld TextWorld, one upstream game selected by its relative path per episode."""

import json
import os
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
import yaml
from alfworld.agents.environment.alfred_tw_env import AlfredTWEnv

ROOT = Path(os.environ["SF_ROOT"])
DATA = Path(os.environ["ALFWORLD_DATA"]) / "json_2.1.1/valid_unseen"


@lru_cache(None)
def environment():
    cfg = yaml.safe_load(
        (ROOT / "benchmark/alfworld/configs/base_config.yaml").read_text()
    )
    env = AlfredTWEnv(cfg, "eval_out_of_distribution")
    files = {str(Path(f).parent.relative_to(DATA)): f for f in env.game_files}
    if not files:
        raise RuntimeError(
            "Missing ALFWorld data. Run bash scripts/setup.sh alfworld-data"
        )
    return env, files


def check(domain, ids):
    env, files = environment()
    if set(ids) - set(files):
        raise ValueError("Missing valid_unseen games. Check ALFWORLD_DATA.")
    if os.environ["SF_SUITE"] == "full" and len(ids) == 145 and set(files) != set(ids):
        raise ValueError("ALFWorld data version mismatch")
    game = Game(ids[0], 3)
    try:
        game.submit_action(game.current["admissible_commands"][0])
    finally:
        game.env.close()
    return len(ids)


class Game:
    def __init__(self, key, cap):
        env, files = environment()
        env.game_files = [files[key]]
        env.config[env.config["general"]["training_method"]]["training"][
            "max_nb_steps_per_episode"
        ] = cap
        self.key, self.trace, self.cap = key, [], cap
        self.env = env.init_env(1)
        obs, info = self.env.reset()
        self.goal = obs[0].split("Your task is to:")[-1].strip()
        self.current = dict(
            observation=obs[0],
            admissible_commands=list(info["admissible_commands"][0]),
            goal=self.goal,
            won=False,
            done=False,
        )
        self.initial = obs[0]

    def init_task(self, *args, **kwargs):
        return self.key, self.current

    def submit_action(self, action):
        obs, score, done, info = self.env.step([action])
        self.trace.append(
            dict(action=action, observation=obs[0], won=bool(info["won"][0]))
        )
        self.current = dict(
            observation=obs[0],
            admissible_commands=list(info["admissible_commands"][0]),
            won=bool(info["won"][0]),
            done=bool(done[0]) or len(self.trace) >= self.cap,
        )
        return self.current


def lightwm(a, game, remote):
    root = ROOT / ".cache/lightwm"
    if not root.exists():
        raise RuntimeError(
            "Use bash scripts/setup.sh lightwm with access to the team repository"
        )
    if (
        subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
        ).strip()
        != "dc1c78d4e579a5e73ac6925d1c67796df876bbd6"
    ):
        raise ValueError("Unexpected LightWM revision")
    sys.path[:0] = [str(root / "src"), str(root / "examples")]
    from alfworld_essa_smoketest import ESSAAgent, AlfworldObserver, run_single_task

    class Agent(ESSAAgent):
        def _initialize_client(self):
            return remote.client

    class Logger:
        def log_event(self, *args, **kwargs):
            pass

        def log_agent_io(self, *args, **kwargs):
            pass

        def start_episode(self, *args, **kwargs):
            pass

        def end_episode(self, *args, **kwargs):
            pass

    agent = Agent(model_name=a.model, env_observer=AlfworldObserver())
    if a.method == "compiled":
        for field in ("task_specs", "subtask_specs"):
            setattr(
                agent,
                field,
                json.loads((ROOT / "code/schemas/alfworld" / (field + ".json")).read_text()),
            )
    run_single_task(
        game,
        agent,
        0,
        game.goal,
        "auto",
        a.max_steps,
        min(15, a.max_steps),
        Logger(),
        1,
    )


def run(a, domain, key, out, remote):
    game = Game(key, a.max_steps)
    try:
        if a.method == "react":
            for _ in range(a.max_steps):
                state = game.current
                text = remote.text(
                    [
                        dict(
                            role="system",
                            content="Choose one admissible command to achieve the goal. Output just that command.",
                        ),
                        dict(
                            role="user",
                            content=json.dumps(
                                dict(
                                    goal=game.goal,
                                    history=game.trace[-8:],
                                    observation=state["observation"],
                                    commands=state["admissible_commands"],
                                )
                            ),
                        ),
                    ]
                )
                if game.submit_action(text)["done"]:
                    break
        else:
            lightwm(a, game, remote)
        return dict(
            reward=float(game.current["won"]),
            initial=game.initial,
            trace=game.trace,
            usage=remote.usage,
        )
    finally:
        game.env.close()
