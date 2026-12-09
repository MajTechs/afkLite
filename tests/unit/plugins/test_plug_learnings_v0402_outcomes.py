"""learnings (plugin) tests split out of test_v0402_outcomes.py in v0.62.1 — dropped with the feature by `afk strip`."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from agentickit import brain, brain_eval, outcomes as oc
from agentickit import learnstore as LST
from agentickit.events import EventLog
from agentickit.models import Event, EventType, Task


def _git(w, *a):
    subprocess.run(["git", "-C", str(w), *a], check=True, capture_output=True)


PY_TRACE = """Traceback (most recent call last):
  File "/home/u/proj/.agentickit/worktrees/t1/src/billing.py", line {n}, in total
    return sum(x.amount for x in items)
  File "/usr/lib/python3.12/site-packages/foo.py", line 9, in bar
TypeError: unsupported operand type(s) for +: 'int' and 'NoneType' at 0x7f{h}
FAILED tests/test_billing.py::test_total - TypeError
"""


class Promotion(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp())
        (self.w / ".agentickit").mkdir(exist_ok=True)   # v0.59: these test the repeat-promotion gate, not auto-accept
        cfg = self.w / ".agentickit" / "config.yaml"
        cfg.write_text((cfg.read_text(encoding="utf-8") if cfg.exists() else "") + "brain:\n  auto_accept: false\n", encoding="utf-8")

    def test_seen_lessons_do_not_count_and_provenance(self):
        LST.propose(self.w, "E1-T1", ["Run migrations before seeding the test db in db/seed.go"], "coder", task="t1")
        r = LST.propose(self.w, "E1-T2", ["Run migrations before seeding the test db in db/seed.go"], "coder", seen_lessons=True)
        self.assertEqual(r["verified"], 0)
        i = LST.load_proposals(self.w)["items"][0]
        self.assertEqual([s["ticket"] for s in i["sources"]], ["E1-T1", "E1-T2"]); self.assertTrue(i["sources"][1]["seen_lessons"])
        r = LST.propose(self.w, "E1-T3", ["Run migrations before seeding the test db in db/seed.go"], "qa")
        self.assertEqual(r["verified"], 1)

    def test_weekly_cap(self):
        texts = ["Pin the node version in CI images", "Escape user input before building SQL fragments",
                 "Retry flaky network fixtures with backoff", "Keep migrations idempotent across reruns"]
        for t in texts:
            LST.propose(self.w, "A-T1", [t]); LST.propose(self.w, "A-T2", [t])
        items = LST.load_proposals(self.w)["items"]
        self.assertEqual(sum(1 for i in items if i["state"] == "verified"), 3)
        self.assertEqual(sum(1 for i in items if i["how"] == "waiting: weekly promotion cap"), 1)


if __name__ == "__main__":
    unittest.main()


