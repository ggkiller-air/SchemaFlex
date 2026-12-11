import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from schemaflex.receipt_index import ReceiptIndex
from schemaflex.variant_join import VariantJoin


class CatalogReceiptTest(unittest.TestCase):
    def setUp(self):
        self.flow = SimpleNamespace(
            actions={"inspect": {"tool": "read_order"}, "lookup": {"tool": "read_product"},
                     "execute_change": {"tool": "change"}, "propose_change": {"kind": "ask"}},
            facts={"account", "profile", "order"})
        self.index = ReceiptIndex(
            {"owner_fact": "account", "parent_fact": "profile", "parent_owner_key": "uid",
             "members_key": "orders", "lookup_action": "read_order", "parameter": "oid",
             "owner_key": "uid", "key": "oid", "columns": ["items"]}, self.flow, {"read_order"})
        self.join = VariantJoin(
            {"lookup_action": "lookup", "order_fact": "order", "tools": ["change"],
             "order_items": "items", "old_key": "iid", "product_key": "pid", "item_name": "name",
             "old_param": "old", "new_param": "new", "available": "available",
             "options": "options", "price": "price"}, self.flow, {"read_product"})

    def test_owner_and_member_must_match(self):
        profile = {"uid": "A", "orders": ["1", "2", "1"]}
        self.assertEqual(self.index.scope({"account": {"value": "B"}, "profile": {"value": profile}}), (None, []))
        owner, members = self.index.scope({"account": {"value": "A"}, "profile": {"value": profile}})
        self.assertEqual(members, ["1", "2"])
        read = {"uid": owner, "oid": "1", "items": ["x"], "private": "omitted"}
        target, row = self.index.row(json.dumps(read), owner, members, "1")
        self.assertEqual(self.index.view({target: row}, members),
                         {"observed": {"1": {"items": ["x"]}}, "uninspected": ["2"]})
        self.assertIsNone(self.index.row(read, "B", members))
        self.assertIsNone(self.index.row(read, owner, members, "2"))
        self.assertIsNone(self.index.row(read, owner, ["2"]))

    def test_reject_mutating_lookup(self):
        with self.assertRaises(ValueError):
            ReceiptIndex(self.index.spec, self.flow, {"change"})
        with self.assertRaises(ValueError):
            VariantJoin(self.join.spec, self.flow, {"change"})

    def test_join_pairs_each_occurrence_with_available_variant(self):
        items = [{"iid": "a0", "pid": "A", "name": "Lamp"}, {"iid": "b0", "pid": "B", "name": "Chair"}]
        catalog = {"A": {"a1": {"available": True}, "a2": {"available": False}},
                   "B": {"b1": {"available": True}}}
        self.assertEqual(self.join.preparations, {"execute_change", "propose_change"})
        self.assertEqual(self.join.products_to_read(items, {}, "a new chair"), ["B"])
        self.assertEqual(self.join.validate({"old": ["a0", "b0"], "new": ["a1", "b1"]}, items, catalog), "")
        for old, new in [(["a0"], ["b1"]), (["a0"], ["a2"]), (["a0"], ["a0"]),
                         (["a0", "a0"], ["a1", "a1"]), (["a0", "b0"], ["a1"])]:
            self.assertTrue(self.join.validate({"old": old, "new": new}, items, catalog))
        self.assertEqual(self.join.validate({"old": ["a0", "a0"], "new": ["a1", "a1"]}, items + items, catalog), "")


if __name__ == "__main__":
    unittest.main()
