"""Optional local JSON tool bridge for chat backends lacking native function calls."""

import argparse
import json
import re
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError


def translate(body):
    tools = body.pop("tools", None)
    choice = body.pop("tool_choice", "auto")
    body.pop("parallel_tool_calls", None)
    if not tools:
        return set()
    available = {t["function"]["name"] for t in tools}
    example_name = next(iter(available)) if choice == "required" and len(available) == 1 else "FUNCTION"
    example = json.dumps({"name": example_name, "arguments": {"key": "value"}}, separators=(",", ":"))
    instructions = (
        "Functions available to you: "
        + json.dumps(tools, ensure_ascii=False)
        + f"\nTo use a tool output only {example} with the actual values. Choose exactly one function."
        if choice == "required"
        else "Functions available to you: "
        + json.dumps(tools, ensure_ascii=False)
        + '\nFor a tool call output only {"name":"FUNCTION","arguments":{"key":"value"}} with the actual values. '
        "Otherwise reply in natural language."
    )
    if isinstance(choice, dict):
        instructions += " Call " + choice["function"]["name"] + "."
    messages = []
    for m in body["messages"]:
        role = m["role"]
        text = m.get("content") or ""
        if role == "tool":
            role = "user"
            text = "Tool result: " + str(text)
        if role in ("system", "developer"):
            role = "user"
        for c in m.get("tool_calls") or []:
            f = c["function"]
            text += "\n" + json.dumps(
                dict(name=f["name"], arguments=json.loads(f["arguments"]))
            )
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += "\n" + text
        else:
            messages.append(dict(role=role, content=text))
    if messages[0]["role"] != "user":
        messages.insert(0, dict(role="user", content=""))
    messages[0]["content"] = instructions + "\n" + messages[0]["content"]
    body["messages"] = messages
    return available if choice != "none" else set()


def convert(response, available):
    if not available:
        return response
    for choice in response["choices"]:
        m = choice["message"]
        raw = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", m.get("content") or "")
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if (
            not isinstance(obj, dict)
            or not isinstance(obj.get("name"), str)
            or obj["name"] not in available
            or not isinstance(obj.get("arguments"), dict)
        ):
            continue
        m.update(
            content=None,
            tool_calls=[
                dict(
                    type="function",
                    id="call_" + uuid.uuid4().hex,
                    function=dict(
                        name=obj["name"], arguments=json.dumps(obj["arguments"])
                    ),
                )
            ],
        )
        choice["finish_reason"] = "tool_calls"
    return response


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, data):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def serve(self):
        if self.path not in ("/v1/chat/completions", "/v1/models", "/health"):
            self.send_error(404)
            return
        headers = {"Content-Type": "application/json"}
        if "Authorization" in self.headers:
            headers["Authorization"] = self.headers["Authorization"]
        data = None
        available = set()
        try:
            if self.command == "POST":
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if body.get("stream"):
                    return self.send_error(400, "Streaming unsupported")
                available = translate(body)
                data = json.dumps(body).encode()
            req = Request(self.server.backend + self.path, data=data, headers=headers)
            with build_opener(ProxyHandler({})).open(req, timeout=600) as r:
                if self.command == "GET":
                    self.reply(r.status, r.read())
                else:
                    self.reply(
                        r.status, json.dumps(convert(json.load(r), available)).encode()
                    )
        except HTTPError as e:
            self.reply(e.code, e.read())
        except Exception as e:
            self.reply(502, json.dumps({"error": type(e).__name__}).encode())

    do_GET = do_POST = serve


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--backend", default="http://127.0.0.1:18000")
    args = p.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.backend = args.backend.rstrip("/")
    server.serve_forever()
