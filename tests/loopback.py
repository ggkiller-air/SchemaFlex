"""Transport tests using synthetic replies and real upstream environments. No external service."""

import argparse, concurrent.futures, json, os, subprocess, tempfile, threading
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = req["messages"]
        user = str(messages[-1]["content"])
        text = '{"answer":"Test reply.","action":"noop","params":{},"patch_ops":[]}'
        if "Decide User A" in user:
            text = (
                "END_CONVERSATION"
                if len(messages) > 4
                else "Please check the status of my phone."
            )
        if "admissible command" in str(messages[0]):
            text = "look"
        result = dict(
            id="chatcmpl-test",
            object="chat.completion",
            created=1,
            model=req["model"],
            choices=[
                dict(
                    index=0,
                    message=dict(role="assistant", content=text),
                    finish_reason="stop",
                )
            ],
            usage=dict(prompt_tokens=10, completion_tokens=12, total_tokens=22),
        )
        if req.get("tool_choice") == "required" and req.get("tools"):
            tool = req["tools"][0]["function"]
            args = {k: "fixture" for k in tool["parameters"].get("required", [])}
            result["choices"][0].update(
                finish_reason="tool_calls",
                message=dict(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        dict(
                            type="function",
                            id="call-test",
                            function=dict(
                                name=tool["name"], arguments=json.dumps(args)
                            ),
                        )
                    ],
                ),
            )
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())


server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}/v1"
root = Path(__file__).resolve().parents[1]
env = {
    k: v
    for k, v in os.environ.items()
    if k in ("HOME", "LANG", "PATH", "LD_LIBRARY_PATH", "ALFWORLD_DATA")
}
env.update(
    OPENAI_API_BASE=base,
    OPENAI_BASE_URL=base,
    OPENAI_API_KEY="fixture",
    SLM_BASE_URL=base,
    USER_BASE_URL=base,
    USER_API_KEY="fixture",
    USER_MODEL="fixture",
    SLM_MODEL_NAME="fixture",
    SF_NO_ENV="1",
    OPENBLAS_NUM_THREADS="1",
    OMP_NUM_THREADS="1",
    HF_HUB_OFFLINE="1",
)
p = argparse.ArgumentParser()
p.add_argument("--lightwm", action="store_true")
p.add_argument("--only")
args = p.parse_args()
cases = [
    "tau2 --domain telecom --solo --method direct",
    "tau2 --domain airline --method schemaflex",
    "tau2 --domain retail --method schemaflex",
    "toolsandbox --suite paper --task-id search_message_with_recency_latest_multiple_user_turn",
    "sopbench --method react",
    "sopbench --method hiagent",
    "sopbench --method schemaflex",
    "sopbench --suite paper --protocol legacy --domain library",
    "tau2 --domain telecom --solo",
    "tau2 --domain telecom --solo --schema compiled",
    "tau2 --domain airline --method react",
    "tau2 --domain retail --method hiagent",
    "tau2 --domain telecom --method schemaflex",
    "toolsandbox --task-id cellular_off",
    "toolsandbox --suite paper --task-id remove_contact_by_phone --method react",
    "toolsandbox --suite paper --task-id remove_contact_by_phone --method hiagent",
    "toolsandbox --suite paper --task-id remove_contact_by_phone --method lightwm-ablation",
    "toolsandbox --suite paper --task-id remove_contact_by_phone --schema compiled",
    "alfworld --method react",
]
cases += [
    "tau2 --domain telecom --scheduler " + x
    for x in ("base", "fixed", "schema_order", "full")
]
cases += ["tau2 --domain telecom --method lightwm-ablation"]
if args.lightwm:
    cases += ["alfworld --method compiled", "alfworld --method lightwm"]
if args.only:
    cases = [case for case in cases if args.only in case]
assert cases


def run(case):
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [
            "bash",
            "scripts/run.sh",
            "--benchmark",
            *case.split(),
            "--max-steps",
            "3",
            "--limit",
            "1",
            "--out",
            tmp,
        ]
        res = subprocess.run(
            cmd, env=env, cwd=root, capture_output=True, text=True, timeout=180
        )
        if res.returncode:
            print("FAILED", case, res.stdout[-550:], res.stderr[-750:], flush=True)
            return False
        data = json.loads((Path(tmp) / "000000/result.json").read_text())
        assert data["status"] == "ok"
        print("PASS", case, flush=True)
        return True


def check_shards():
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [
            "bash",
            "scripts/run.sh",
            "--benchmark",
            "sopbench",
            "--method",
            "react",
            "--limit",
            "2",
            "--max-steps",
            "3",
            "--out",
            tmp,
        ]
        agg = ["bash", "scripts/aggregate.sh", tmp]

        def launch(argv, ok=True):
            proc = subprocess.run(
                argv, env=env, cwd=root, capture_output=True, text=True, timeout=90
            )
            assert (proc.returncode == 0) == ok, (
                argv,
                proc.stdout[-400:],
                proc.stderr[-700:],
            )
            return proc.stdout

        launch(cmd + ["--shard", "0/2"])
        partial = json.loads(launch(agg, False))["total"]
        assert partial["success_rate"] is None and partial["missing"] == 1
        first = Path(tmp) / "000000/result.json"
        mtime = first.stat().st_mtime_ns
        launch(cmd + ["--shard", "1/2"])
        launch(cmd)
        assert first.stat().st_mtime_ns == mtime
        launch(cmd + ["--seed", "932"], False)
        total = json.loads(launch(agg))["total"]
        assert total["completed"] == 2 and total["success_rate"] is not None
        print(
            "PASS sharding, incomplete aggregation, resume and seed protection",
            flush=True,
        )


try:
    if not args.only or "shard" in args.only or "sopbench --method react" in args.only:
        check_shards()
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        results = list(pool.map(run, cases))
    assert all(results)
finally:
    server.shutdown()
