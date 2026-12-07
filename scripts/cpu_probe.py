"""Two linked read-only requests in the project's local tau2 Telecom simulator."""

import argparse
import json
from pathlib import Path
import re
import socket
import subprocess
import time
from urllib.request import build_opener, ProxyHandler, Request

from tau2.domains.telecom.environment import get_environment

p = argparse.ArgumentParser()
p.add_argument(
    "model", choices=["Gemma-3-4B-IT", "Llama-3.1-8B", "Llama-3.1-8B-Instruct"]
)
p.add_argument("--out", type=Path, required=True)
p.add_argument("--root", type=Path, default=Path("models/gguf"))
p.add_argument("--server", default="llama-server")
args = p.parse_args()
args.out.mkdir(exist_ok=True, parents=True)
path = args.root / (args.model + "-Q4_K_M.gguf")
meta = json.loads(path.with_suffix(".json").read_text())
assert path.stat().st_size == meta["layer"]["size"]
env = get_environment()
tools = [t.openai_schema["function"] for t in env.get_tools()]
prompt = (
    "You are a telecom support agent. Select one tool for the current request. "
    'Respond only with one JSON object in this format: {"name":"tool name","arguments":{"parameter":"value"}}. '
    "Use the exact parameter names. Do not invent missing information.\nAvailable tools:\n"
    + json.dumps(tools, separators=(",", ":"))
    + "\n"
)
base = args.model == "Llama-3.1-8B"
record = dict(
    model=args.model,
    weights=meta,
    runtime="llama.cpp b13044 CPU",
    tools=len(tools),
    mode="text completion" if base else "chat template",
    prompt=prompt,
    steps=[],
)
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
url = f"http://127.0.0.1:{port}"
client = build_opener(ProxyHandler({}))


def choose(request):
    text = prompt + request + "\nTool call (JSON):"
    body = dict(temperature=0, seed=300, max_tokens=128, model=args.model)
    if base:
        body.update(prompt=text, stop=["\n\n", "\nRequest:", "\nCustomer:"])
        endpoint = "/v1/completions"
    else:
        body.update(messages=[{"role": "user", "content": text}])
        endpoint = "/v1/chat/completions"
    req = Request(
        url + endpoint,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with client.open(req, timeout=300) as response:
        result = json.load(response)
    output = result["choices"][0]
    raw = output["text"] if base else output["message"]["content"]
    step = dict(
        request=request, raw=raw, usage=result["usage"], finish=output["finish_reason"]
    )
    record["steps"].append(step)
    print(args.model, step, flush=True)
    block = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw.strip(), re.S)
    try:
        call = json.loads(block.group(1) if block else raw.strip())
        if isinstance(call, dict) and isinstance(call.get("arguments"), dict):
            step["parsed"] = call
            return call.get("name"), call["arguments"]
    except ValueError:
        pass
    return None, {}


def test():
    first = "Customer: My phone number is 555-123-2002. Could you look up my account?"
    fn, params = choose(first)
    if fn != "get_customer_by_phone" or params != {"phone_number": "555-123-2002"}:
        return "lookup_failed"
    customer = env.use_tool(fn, **params)
    record["steps"][-1]["returned_customer_id"] = customer.customer_id
    if customer.customer_id != "C1001":
        return "unexpected_customer"
    second = (
        first
        + "\nTool result: "
        + json.dumps({"customer_id": customer.customer_id})
        + "\nCustomer: Now retrieve my most recent bill, just one please."
    )
    fn, params = choose(second)
    if fn != "get_bills_for_customer" or params != {
        "customer_id": customer.customer_id,
        "limit": 1,
    }:
        return "bill_request_failed"
    bills = env.use_tool(fn, **params)
    record["steps"][-1]["bills_returned"] = len(bills)
    return "passed" if len(bills) == 1 else "unexpected_bill_count"


cmd = [
    args.server,
    "-m",
    str(path),
    "-ngl",
    "0",
    "-t",
    "12",
    "-tb",
    "16",
    "-c",
    "4096",
    "-np",
    "1",
    "--host",
    "127.0.0.1",
    "--port",
    str(port),
    "--alias",
    args.model,
]
with (args.out / (args.model + ".log")).open("w") as log:
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(180):
            if proc.poll() is not None:
                raise RuntimeError("llama-server exited during startup")
            try:
                with client.open(url + "/health", timeout=2) as r:
                    if json.load(r)["status"] == "ok":
                        break
            except OSError:
                pass
            time.sleep(1)
        else:
            raise TimeoutError("server startup")
        record["result"] = test()
        print(args.model, record["result"], flush=True)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        (args.out / (args.model + ".json")).write_text(
            json.dumps(record, indent=2) + "\n"
        )
