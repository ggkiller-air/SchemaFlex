import json
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from schemaflex.eca import Workflow

def spec(selector):
    return {"facts":{"target":{"description":"current target","from":["user"]},
        "details":{"description":"details","from":["ok:lookup"],"scope":["target"],"read":{"ok:lookup":selector}},
        "receipt":{"description":"lookup returned","from":["ok:lookup"],"scope":["target"],"read":{"ok:lookup":{"received":True}}}},
        "actions":{"ask":{"kind":"ask","instruction":"target","when":[{}]}}}

class Receipts(unittest.TestCase):
    def test_paths_and_scope(self):
        flow=Workflow(spec({"path":["attributes","value"]}),{"lookup":[]})
        state={}
        flow.ingest(state,{"user"},"a",{"target":{"value":"a","quote":"a"}},1)
        self.assertEqual(flow.writable({"ok:lookup"}),{})
        flow.ingest(state,{"error:lookup"},"failed",{},2,tool_result="failed")
        self.assertNotIn("receipt",state)
        raw=json.dumps({"attributes":{"value":False}})
        flow.ingest(state,{"ok:lookup"},raw,{"details":{"value":"bad","quote":raw}},3,tool_result=raw)
        self.assertIs(state["details"]["value"],False)
        self.assertIs(state["receipt"]["value"],True)
        flow.ingest(state,{"ok:lookup"},"{}",{},4,tool_result="{}")
        self.assertNotIn("details",state)
        flow.ingest(state,{"user"},"b",{"target":{"value":"b","quote":"b"}},5)
        self.assertNotIn("receipt",state)
    def test_invalid_selector(self):
        with self.assertRaises(ValueError):
            Workflow(spec({"path":"field"}),{"lookup":[]})

if __name__=="__main__": unittest.main()
