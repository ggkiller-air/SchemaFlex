"""Regenerate a Retail development declaration using only public benchmark sources and the frozen base."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

from openai import OpenAI

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from compile_dialogue import inputs
from direct import decode_output


def generate(kind, out):
    source = inputs("retail")
    base = json.loads((HERE.parent / "failure-clusters" / "base.json").read_text())
    instruction = (HERE / f"{kind}-instruction.txt").read_text().rstrip("\n")
    prompt = "\n".join((instruction, json.dumps({k: source[k] for k in ("policy", "tools", "types")},
                                               ensure_ascii=False), json.dumps(base)))
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{kind}-prompt.txt").write_text(prompt)
    client = OpenAI(base_url=os.environ["SCHEMAGEN_BASE_URL"], api_key=os.environ["SCHEMAGEN_API_KEY"],
                    timeout=300, max_retries=2)
    with client.responses.stream(model="gpt-6.2-astra", input=prompt, reasoning={"effort": "medium"},
                                 max_output_tokens=4000, store=False) as stream:
        response = stream.get_final_response()
    (out / f"{kind}-response.txt").write_text(response.output_text)
    if response.status != "completed":
        raise RuntimeError(response.status)
    (out / f"{kind}.json").write_text(json.dumps(decode_output(response.output_text), indent=2) + "\n")
    provenance = {"model": response.model, "status": response.status, "usage": response.usage.model_dump(),
                  "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()}
    (out / f"{kind}-provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("focus", "draft", "count"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    generate(args.kind, args.output)
