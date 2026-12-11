import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from schemaflex.eca import Workflow, selection_schema


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.flow = Workflow({
            "facts": {
                "alias": {"description": "alias", "from": ["user"]},
                "tag": {"description": "tag", "from": ["user"]},
                "target": {"description": "asset", "from": ["user"]},
                "consent": {"description": "consent to target", "from": ["reply:propose"], "scope": ["target"]},
                "receipt": {"description": "tool receipt", "from": ["ok:move"], "scope": ["target"]},
            },
            "actions": {
                "propose": {"kind": "ask", "when": [{"alias": "$known"}, {"tag": "$known"}], "instruction": "propose"},
                "move": {"kind": "call", "tool": "move", "when": [{"consent": True}], "bind": {"asset": "target"}, "instruction": "move asset"},
                "end": {"kind": "finish", "when": [{"receipt": "$known"}], "instruction": "report receipt"},
            },
        }, {"move": ["asset"]})
        self.state = {}

    def observe(self, events, text, **facts):
        self.flow.ingest(self.state, set(events), text, {k: {"value": v, "quote": text} for k, v in facts.items()}, 1)

    def test_alternative_entries(self):
        for field in ("alias", "tag"):
            self.state.clear()
            self.observe(["user"], "blue", **{field: "blue"})
            self.assertIn("propose", self.flow.eligible(self.state))

    def test_receipt_requires_tool_evidence(self):
        self.observe(["user"], "asset A done", target="A", receipt="done")
        self.assertNotIn("end", self.flow.eligible(self.state))
        self.observe(["error:move"], "failed", receipt="done")
        self.flow.ingest(self.state, {"ok:move"}, "pending", {"receipt": {"value": True, "quote": "done"}}, 2)
        self.assertNotIn("end", self.flow.eligible(self.state))
        self.observe(["ok:move"], "receipt #R", receipt="R")
        self.assertIn("end", self.flow.eligible(self.state))

    def test_consent_does_not_move_with_target(self):
        self.observe(["user"], "A", target="A")
        self.observe(["user", "reply:propose"], "yes", consent=True)
        rule = self.flow.eligible(self.state)["move"]
        self.assertEqual(self.flow.arguments(rule, self.state, {"asset": "B"}), {"asset": "A"})
        self.observe(["user", "reply:propose"], "switch to B", target="B", consent=True)
        self.assertNotIn("move", self.flow.eligible(self.state))
        self.observe(["user"], "back to A", target="A")
        self.assertNotIn("move", self.flow.eligible(self.state))

    def test_decoding_requires_text_and_only_unbound_tool_arguments(self):
        menu = {
            "ask": {"kind": "ask"},
            "move": {"kind": "call", "parameters": {"asset": {"type": "string"}, "zone": {"type": "string"}},
                     "bound": {"asset": "target"}, "required": ["asset", "zone"]},
        }
        message, call = selection_schema(menu)["anyOf"]
        self.assertIn("message", message["required"])
        self.assertEqual(message["properties"]["action"]["enum"], ["ask"])
        self.assertIn("arguments", call["required"])
        args = call["properties"]["arguments"]
        self.assertEqual(list(args["properties"]), ["zone"])
        self.assertEqual(args["required"], ["zone"])
        self.assertFalse(args["additionalProperties"])


if __name__ == "__main__":
    unittest.main()
