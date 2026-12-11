import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from schemaflex import qwen_execution
from schemaflex.receipt_index import ReceiptIndex
from schemaflex.eca import Workflow
from schemaflex.tau2.eca_agent import Dialogue, ECAAgent
from tau2.data_model.message import ToolMessage, UserMessage


class QwenExecutionTest(unittest.TestCase):
    def setUp(self):
        self.agent = object.__new__(ECAAgent)
        self.agent.use_qwen_profile = True
        self.agent.params = {"change": {"type": "object", "properties": {"target_id": {"type": "string"}},
                                        "required": ["target_id"]}}
        rule = {"kind": "call", "tool": "change", "instruction": "change the target",
                "when": [{}], "confirm_before_call": "change this target"}
        self.agent.flow = Workflow({"actions": {"change": rule},
                                    "facts": {"target": {"from": ["ok:change"], "description": "asset"}}},
                                   {"change": ["target_id"]})
        self.state = Dialogue(verified_values={"X203"})
        self.reviews = 0

        def decide(instruction, payload, label, output_schema=None):
            if label == "eca_review_consent":
                self.reviews += 1
                return {"verdict": "authorize_exact"}
            return {"action": "change", "arguments": {"target_id": "X203"}}

        self.agent.ask_json = decide

    def step(self, text):
        return self.agent.generate_next_message(UserMessage(role="user", content=text), self.state)[0]

    def test_natural_authorization_preserves_the_arguments(self):
        self.assertFalse(self.step("Request a change").tool_calls)
        result = self.step("Yes, please proceed exactly as shown for X203.")
        self.assertEqual(self.reviews, 1)
        self.assertEqual(result.tool_calls[0].arguments, {"target_id": "X203"})

    def test_reject_before_model_review(self):
        for text in ("Yes, that's the order.", "Yes, change X204.", "Yes, but only if the price is lower.",
                     "Yes. Also update my other order.", "Do not change that target."):
            self.step("Please prepare the change")
            self.assertFalse(self.step(text).tool_calls)
        self.assertEqual(self.reviews, 0)

    def test_followup_request_is_not_authorization(self):
        self.agent.block_refused_writes = True
        self.step("Prepare the change")
        self.assertFalse(self.step("YES. Now please transfer me to complete it.").tool_calls)
        self.assertEqual(self.reviews, 0)

    def test_tool_refusal_blocks_same_typed_arguments(self):
        self.agent.block_refused_writes = True
        self.step("Please prepare the change")
        call = self.step("YES").tool_calls[0]
        result = ToolMessage(role="tool", id=call.id, content="Error: Unsupported terms", error=True)
        reply, state = self.agent.generate_next_message(result, self.state)
        self.assertFalse(reply.tool_calls)
        self.assertIsNone(state.pending_proposal)
        self.assertEqual(state.rejected_writes[0]["arguments"], {"target_id": "X203"})
        self.assertFalse(self.step("YES").tool_calls)

    def test_known_write_is_protected_even_without_schema_annotation(self):
        del self.agent.flow.actions["change"]["confirm_before_call"]
        self.agent.write_tools = {"change"}
        self.assertFalse(self.step("Please change X203").tool_calls)
        self.assertEqual(self.state.pending_proposal["arguments"], {"target_id": "X203"})
        self.assertEqual(self.step("YES").tool_calls[0].arguments, {"target_id": "X203"})

    def test_missing_id_and_rejected_repeat(self):
        self.state.verified_values.clear()
        self.step("Please change it")
        self.assertIsNone(self.state.pending_proposal)
        self.state.verified_values.update(qwen_execution.receipt_values('{"target_id":"X203"}'))
        self.assertFalse(self.step("Prepare the change").tool_calls)
        self.assertIsNotNone(self.state.pending_proposal)
        self.assertFalse(self.step("No, please correct that.").tool_calls)
        self.assertIsNone(self.state.pending_proposal)
        self.assertFalse(self.step("I changed my mind.").tool_calls)
        self.assertIsNotNone(self.state.pending_proposal)

    def test_background_receipt_preserves_active_order_and_refreshes_after_write(self):
        flow = self.agent.flow
        flow.facts.update({"account": {"from": []}, "profile": {"from": []}})
        flow.actions["order_lookup"] = {"tool": "read"}
        self.agent.receipt_index = ReceiptIndex({
            "owner_fact": "account", "parent_fact": "profile", "parent_owner_key": "uid",
            "members_key": "orders", "lookup_action": "order_lookup", "parameter": "oid",
            "owner_key": "uid", "key": "oid", "columns": ["status"]}, flow, {"read"})
        self.agent.write_tools = {"change"}
        self.state.facts = {"account": {"value": "A"}, "profile": {"value": {"uid": "A", "orders": ["1", "2"]}},
                            "target": {"value": "1"}}
        self.agent.index_scope(self.state)
        self.state.pending_tool["r"] = "read"
        self.state.index_requests["r"] = ("2", True)
        receipt = {"oid": "2", "uid": "A", "status": "pending"}
        self.agent.observe(ToolMessage(role="tool", id="r", content=json.dumps(receipt)), self.state)
        self.assertEqual(self.state.facts["target"]["value"], "1")
        self.assertEqual(self.state.indexed_rows, {"2": {"status": "pending"}})
        self.assertEqual(self.state.recent, [])
        self.state.pending_tool["w"] = "change"
        receipt["status"] = "done"
        self.agent.observe(ToolMessage(role="tool", id="w", content=json.dumps(receipt)), self.state)
        self.assertEqual(self.state.indexed_rows, {"2": {"status": "done"}})
        self.state.facts["account"]["value"] = "B"
        self.agent.index_scope(self.state)
        self.assertEqual(self.state.indexed_rows, {})


if __name__ == "__main__":
    unittest.main()
