"""Expand a protocol into ordinary single-method invocations, one served model at a time."""

import argparse, json, shlex, subprocess, os
from pathlib import Path

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--experiment", required=True, choices=["rq1", "rq2", "rq3", "rq4"])
p.add_argument("--benchmark")
p.add_argument("--out", type=Path)
p.add_argument("--plan", action="store_true")
a, extra = p.parse_known_args()
if set(extra) & {
    "--method",
    "--scheduler",
    "--domain",
    "--schema",
    "--solo",
    "--protocol",
}:
    p.error("Use a single run to override the method or controller.")
rows = json.loads(Path("configs/experiments", a.experiment + ".json").read_text())
count = 0
for i, row in enumerate(rows):
    if a.benchmark and row["benchmark"] != a.benchmark:
        continue
    for method in row.pop("methods", ["schemaflex"]):
        cmd = ["bash", "scripts/run.sh", "--method", method]
        for k, v in row.items():
            cmd.append("--" + k)
            if v is not True:
                cmd.append(str(v))
        if a.out:
            cmd += ["--out", str(a.out / f"{i:02}-{row['benchmark']}-{method}")]
        cmd += extra
        print(shlex.join(cmd), flush=True)
        if not a.plan:
            env = dict(os.environ, SF_NO_ENV="1", SCHEMAFLEX_HILO="0")
            subprocess.run(cmd, check=True, env=env)
        count += 1
if not count:
    p.error("No matching benchmark")
