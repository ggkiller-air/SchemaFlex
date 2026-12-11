import unittest
import json
from pathlib import Path
from types import SimpleNamespace

from schemaflex.catalog_count import CatalogCount
from schemaflex.eca import Workflow
from schemaflex.operation_draft import OperationDraft
from schemaflex.tau2.eca_agent import Dialogue, ECAAgent
from tau2.data_model.message import UserMessage


class DraftTest(unittest.TestCase):
    def setUp(self):
        self.agent = object.__new__(ECAAgent)
        self.agent.use_qwen_profile = True
        self.agent.write_tools = {"change"}
        self.agent.params = {"change": {"type": "object", "properties": {"target_id": {"type": "string"},
                             "count": {"type": "integer"}}, "required": ["target_id", "count"]}}
        facts = {"target": {"description": "verified", "from": ["ok:change"]},
                 "consent": {"description": "exact yes", "from": ["reply:prepare"]}}
        actions = {"prepare": {"kind": "ask", "when": [{"target": "$known", "consent": "$missing"}],
                               "instruction": "collect count"},
                   "write": {"kind": "call", "when": [{"target": "$known", "consent": True}],
                             "bind": {"target_id": "target"}, "tool": "change", "instruction": "change count"}}
        self.agent.flow = Workflow({"facts": facts, "actions": actions}, {"change": ["target_id", "count"]})
        self.spec = {"operations": {"prepare": "write"}, "evidence_facts": ["target"], "instruction": "stage"}
        self.agent.draft = OperationDraft(self.spec, self.agent.flow, {"change"}, set())
        self.state = Dialogue(facts={"target": {"value": "X203"}}, verified_values={"X203"})
        self.decision = {"action": "prepare_call", "arguments": {"count": 2}}
        self.agent.ask_json = lambda inst, payload, label, *args: (
            self.decision if label == "eca_draft" else {"action": "prepare", "message": "start"})

    def step(self, message):
        return self.agent.generate_next_message(UserMessage(role="user", content=message), self.state)[0]

    def test_staged_call_requires_immediately_preceding_exact_proposal(self):
        self.assertFalse(self.step("Change count to two.").tool_calls)
        self.decision = {"action": "prepare_call", "arguments": {"count": 9}}
        self.assertEqual(self.step("YES").tool_calls[0].arguments, {"target_id": "X203", "count": 2})

    def test_missing_input_cannot_be_authorized(self):
        self.decision = {"action": "ask_customer", "message": "Which count?"}
        self.assertEqual(self.step("Change count.").content, "Which count?")
        self.assertIsNone(self.state.pending_proposal)
        self.assertTrue(self.state.suppress_reply_source)
        self.assertFalse(self.step("YES").tool_calls)

    def test_different_business_guard_rejected(self):
        self.agent.flow.actions["write"]["when"][0]["target"] = "closed"
        with self.assertRaises(ValueError):
            OperationDraft(self.spec, self.agent.flow, {"change"}, set())

    def test_focus_selection_cannot_escape_verified_receipts(self):
        self.agent.focus_spec = {"active_fact": "target", "select": "choose"}
        self.agent.receipt_index = SimpleNamespace(view=lambda records, keys: {k: records[k] for k in keys})
        self.state.indexed_rows = {"X204": {"status": "open"}, "OTHER": {"status": "open"}}
        for key in ("OTHER", "unknown", "ABSTAIN", "X204"):
            self.agent.ask_json = lambda *a: {"target": key, "request": "resolve"}
            choice = self.agent.choose_focus(self.state, ["X203", "X204"])
            self.assertEqual(choice.get("target"), key if key in ("X204", "ABSTAIN") else None)

class CatalogCountTest(unittest.TestCase):
    def setUp(self):
        flow = SimpleNamespace(actions={"inspect": {"tool": "lookup"}})
        self.counter = CatalogCount({"product_action": "lookup", "order_items": "items", "item_name": "name",
                                     "product_id": "pid", "response_name": "name", "variants": "variants",
                                     "available": "stock", "detect": "decide"}, flow, {"lookup"})
        self.request = {"product": "A", "source_name": "lamp", "question": "How many available?"}

    def test_count_question_and_name_must_share_the_clause(self):
        text = "How many lamp options are available? I'd also like to return a chair."
        self.assertTrue(self.counter.explicitly_counted(text, "Lamp"))
        self.assertFalse(self.counter.explicitly_counted(text, "Chair"))
        self.assertFalse(self.counter.explicitly_counted("I want to exchange this lamp for a different option.", "Lamp"))
        self.counter.grounded = True
        agent = SimpleNamespace(ask_json=lambda *args: {"product": "B", "message": 0})
        self.assertIsNone(self.counter.question(agent, Dialogue(customer_requests=[text]), {"A":"lamp","B":"chair"}))
        agent.ask_json = lambda *args: {"product": "A", "message": 0}
        self.assertEqual(self.counter.question(agent, Dialogue(customer_requests=[text]), {"A":"lamp"})["product"], "A")

    def test_generated_nested_paths(self):
        path = Path(__file__).resolve().parents[1] / "code/schemagen/domains/retail/structured-development/focus-iterations/count.json"
        spec = json.loads(path.read_text())
        flow = SimpleNamespace(actions={"inspect_product": {"tool": "get_product_details"}})
        counter = CatalogCount(spec, flow, {"get_product_details"})
        row = {"product_id": "A", "name": "lamp", "variants": {"x": {"available": True}}}
        self.assertEqual(counter.count(row, self.request)["available"], 1)
        self.assertIsNone(counter.count({**row, "name": "desk"}, self.request))

    def test_count_requires_matching_complete_receipt(self):
        data = {"pid": "A", "name": "lamp", "variants": {"x": {"stock": True}, "y": {"stock": False}}}
        self.assertEqual(self.counter.count(data, self.request)["available"], 1)
        self.assertIsNone(self.counter.count({**data, "pid": "B"}, self.request))
        self.assertIsNone(self.counter.count({**data, "variants": {"x": {"stock": "true"}}}, self.request))
        self.assertEqual(self.counter.count({**data, "variants": {}}, self.request)["available"], 0)

    def test_scope_and_deduplication(self):
        index = {"1": {"items": [{"name": "lamp", "pid": "A"}]}, "2": {"items": [{"name": "chair", "pid": "B"}]}}
        products = self.counter.candidates(index, ["1"])
        self.assertEqual(products, {"A": "lamp"})
        state = Dialogue(customer_requests=[self.request["question"]])
        agent = SimpleNamespace(ask_json=lambda *args: {"product": "A", "message": 0})
        self.assertEqual(self.counter.question(agent, state, products), self.request)
        state.count_delivered.append({**self.request, "available": 4})
        self.assertIsNone(self.counter.question(agent, state, products))
        agent.ask_json = lambda *args: {"product": "B", "message": 0}
        self.assertIsNone(self.counter.question(agent, state, products))



if __name__ == "__main__":
    unittest.main()
