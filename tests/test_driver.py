import json, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from aggregate import summarize
from text_tools import translate, convert, Handler
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import ProxyHandler, build_opener
import threading
import run
from unittest.mock import patch


class Driver(unittest.TestCase):
    def test_single_required_tool_example(self):
        body = {
            "messages": [{"role": "user", "content": "look up the customer"}],
            "tools": [{"function": {"name": "lookup"}}],
            "tool_choice": "required",
        }
        self.assertEqual(translate(body), {"lookup"})
        self.assertIn('{"name":"lookup","arguments":', body["messages"][0]["content"])

    def test_research_split(self):
        for bench in ("tau2", "sopbench", "toolsandbox"):
            args = ["run", "--benchmark", bench]
            with patch.object(sys, "argv", args):
                full = run.tasks(run.args())
            parts = {}
            for side in ("dev", "blind"):
                with patch.object(sys, "argv", args + ["--split", side]):
                    parts[side] = set(run.tasks(run.args()))
            self.assertFalse(parts["dev"] & parts["blind"])
            self.assertEqual(parts["dev"] | parts["blind"], set(full))
            with patch.object(sys, "argv", args + ["--split", "dev", "--limit", "1"]):
                self.assertEqual(run.tasks(run.args()), [next(t for t in full if t in parts["dev"])])

    def test_sizes(self):
        for bench, full, paper in [
            ("tau2", 2449, 2449),
            ("toolsandbox", 1032, 54),
            ("sopbench", 830, 261),
            ("alfworld", 145, 50),
        ]:
            for name, size in [("full", full), ("paper", paper)]:
                with patch.object(
                    sys, "argv", ["run", "--benchmark", bench, "--suite", name]
                ):
                    tasks = run.tasks(run.args())
                    self.assertEqual(len(tasks), size)
                    self.assertEqual(
                        set(tasks), set(t for i in range(7) for t in tasks[i::7])
                    )

    def test_main_protocol(self):
        rows = run.read("configs/experiments/ours.json")
        self.assertEqual({row["benchmark"] for row in rows}, {"tau2", "sopbench", "toolsandbox"})
        for row in rows:
            self.assertEqual(row["suite"], "no-rapidapi" if row["benchmark"] == "toolsandbox" else "full")
            self.assertEqual(row["methods"], ["schemaflex"])
            with patch.dict(run.os.environ, {}, clear=True), patch.object(sys, "argv", ["run", "--benchmark", row["benchmark"]]):
                args = run.args()
                self.assertEqual(args.suite, row["suite"])
                self.assertEqual(args.user_model, "deepseek-v4-flash")
                self.assertEqual(args.user_timeout, 120)
                self.assertEqual(args.schema, "compiled")
                if args.benchmark == "tau2":
                    self.assertEqual(args.scheduler, "base")
                    self.assertEqual(args.judge_model, "openai/responses/gpt-6.2-sol")
                    for domain in ("airline", "retail", "telecom"):
                        run.prepare(args, domain)
                        folder = Path(run.os.environ["SCHEMAFLEX_SPEC_DIR"])
                        self.assertTrue((folder / "task_spec.json").is_file())
                        self.assertEqual(folder.name, domain + "_compiled")

    def test_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run.write(
                root / "manifest.json",
                {"config": {"seed": 1}, "tasks": [["d", "a"], ["d", "b"]]},
            )
            for i, task in enumerate("ab"):
                d = root / f"{i:06d}"
                d.mkdir()
                run.write(
                    d / "result.json",
                    dict(index=i, domain="d", task=task, seed=1, status="ok", reward=i),
                )
                result = summarize(root)["total"]
                self.assertEqual(result["success_rate"], 0.5 if i else None)
            run.write(
                d / "result.json",
                dict(index=1, domain="d", task="b", seed=1, status="error"),
            )
            self.assertIsNone(summarize(root)["total"]["success_rate"])

    def test_text(self):
        body = {
            "messages": [{"role": "user", "content": "query"}],
            "tools": [{"function": {"name": "lookup"}}],
        }
        allowed = translate(body)
        for fn in ("lookup", "other"):
            output = {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                dict(name=fn, arguments={"value": "17"})
                            )
                        }
                    }
                ]
            }
            data = convert(output, allowed)["choices"][0]["message"]
            self.assertEqual("tool_calls" in data, fn == "lookup")

    def test_health_proxy(self):
        class Backend(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                if self.path == "/v1/models":
                    self.wfile.write(b'{"data":[]}')

        with (
            ThreadingHTTPServer(("127.0.0.1", 0), Backend) as backend,
            ThreadingHTTPServer(("127.0.0.1", 0), Handler) as proxy,
        ):
            proxy.backend = f"http://127.0.0.1:{backend.server_port}"
            for server in (backend, proxy):
                threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                client = build_opener(ProxyHandler({}))
                for route, expected in [
                    ("/health", b""),
                    ("/v1/models", b'{"data":[]}'),
                ]:
                    with client.open(
                        f"http://127.0.0.1:{proxy.server_port}{route}", timeout=3
                    ) as response:
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.read(), expected)
            finally:
                proxy.shutdown()
                backend.shutdown()

    def test_frozen_ids(self):
        for domain, ids in run.read("configs/tasksets/tau2-full.json").items():
            self.assertEqual(
                ids,
                [
                    r["id"]
                    for r in run.read(
                        f"benchmark/tau2/data/tau2/domains/{domain}/tasks.json"
                    )
                ],
            )
        for domain, ids in run.read("configs/tasksets/sopbench-full.json").items():
            self.assertEqual(
                ids,
                [
                    f"{k}/{i}"
                    for k, group in run.read(
                        f"benchmark/sopbench/data/{domain}_tasks.json"
                    ).items()
                    for i in range(len(group))
                ],
            )
        self.assertTrue(
            set(run.read("configs/tasksets/telecom-strat90.json"))
            <= set(run.read("configs/tasksets/tau2-full.json")["telecom"])
        )
        self.assertTrue(
            set(run.read("configs/tasksets/alfworld-paper50.json"))
            <= set(run.read("configs/tasksets/alfworld-valid-unseen.json"))
        )


if __name__ == "__main__":
    unittest.main()
