"""Offline branch coverage with synthetic intent input. Never write benchmark scores."""

import json, collections, traceback
from bridge import load, sf, evaluate


class Fixture:
    def extract(self, *args):
        return self.t["user_goal"], dict(self.t["user_known"])

    def fill(self, *args):
        return None


f = Fixture()
errors = collections.Counter()
for d in json.load(open("configs/tasksets/sopbench-full.json")):
    tasks, setup, c = load(d)
    n = 0
    for k, t in tasks.items():
        try:
            f.t = t
            msgs, db, v = sf.run_task(d, t, c, f, *setup, None)
            assert not v["parse_unmatched"], (d, k, v["parse_unmatched"])
            assert "success" in evaluate(d, t, msgs, db)
            n += 1
        except Exception as e:
            if not errors[type(e).__name__]:
                traceback.print_exc()
            errors[type(e).__name__] += 1
    print(d, n, "/", len(tasks), errors, flush=True)
assert not errors
