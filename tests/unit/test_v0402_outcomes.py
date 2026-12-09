"""v0.40.2: outcome record, failure fingerprints, kept reads, lesson promotion (taint + weekly cap + provenance)."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from agentickit import brain, brain_eval, outcomes as oc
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


class Fingerprint(unittest.TestCase):
    def test_same_failure_same_hash_across_noise(self):
        a = oc.fingerprint(PY_TRACE.format(n=12, h="aa11"))
        b = oc.fingerprint(PY_TRACE.format(n=48, h="bb22").replace("/home/u/proj/.agentickit/worktrees/t1", "C:\\work\\proj"))
        self.assertEqual(a, b)
        self.assertEqual(len(a), 12)

    def test_different_failure_different_hash(self):
        a = oc.fingerprint(PY_TRACE.format(n=1, h="1"))
        c = oc.fingerprint(PY_TRACE.format(n=1, h="1").replace("TypeError", "KeyError"))
        self.assertNotEqual(a, c)
        self.assertEqual(oc.fingerprint(""), "")
        self.assertNotEqual(oc.fingerprint("x", "review"), oc.fingerprint("x", "check"))

    def test_js_frames(self):
        t = "Error: expected 3 got 4\n    at sum (/a/b/src/math.ts:10:5)\n    at Object.<anonymous> (/a/node_modules/x/y.js:1:1)\n"
        self.assertEqual(oc.fingerprint(t), oc.fingerprint(t.replace("10:5", "99:1").replace("3 got 4", "7 got 8")))


@unittest.skipUnless(shutil.which("git"), "git not installed")
class Record(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp())
        _git(self.w, "init", "-q", "-b", "main"); _git(self.w, "config", "user.email", "t@t"); _git(self.w, "config", "user.name", "t")
        (self.w / "a.py").write_text("x=1\n"); _git(self.w, "add", "-A"); _git(self.w, "commit", "-qm", "init")
        _git(self.w, "checkout", "-qb", "afk/e1-t1"); (self.w / "b.py").write_text("y=2\n"); _git(self.w, "add", "-A"); _git(self.w, "commit", "-qm", "work")
        _git(self.w, "checkout", "-q", "main"); _git(self.w, "merge", "-q", "--no-ff", "afk/e1-t1", "-m", "Merge E1-T1")
        self.commit = subprocess.run(["git", "-C", str(self.w), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        (self.w / ".agentickit").mkdir(exist_ok=True)
        self.log = EventLog(self.w / ".agentickit" / "events.db")
        t = Task(title="E1-T1 add b", initial_agent="manager", initial_prompt="x")
        self.log.upsert_task(t); self.tid = t.id
        A = lambda **k: self.log.append(Event(task_id=t.id, **k))
        A(type=EventType.agent_turn, agent="coder", data={"model": "claude-sonnet-4-5", "in": 1000, "out": 200})
        A(type=EventType.agent_started, agent="coder")
        A(type=EventType.agent_started, agent="reviewer")
        A(type=EventType.agent_started, agent="coder")   # sent back once
        A(type=EventType.tool_called, agent="coder", data={"tool": "Read", "input": json.dumps({"file_path": str(self.w / "a.py")})})
        A(type=EventType.tool_called, agent="coder", data={"tool": "Edit", "input": json.dumps({"file_path": "b.py"})})
        A(type=EventType.checks_finished, data={"ok": False, "items": [{"name": "tests", "ok": False, "fp": "abc123abc123"}]})
        A(type=EventType.checks_finished, data={"ok": True, "items": [{"name": "tests", "ok": True}]})
        A(type=EventType.needs_human_raised, data={})
        A(type=EventType.merge_completed, data={"ticket": "E1-T1", "commit": self.commit, "into": "main"})
        rd = self.w / ".brain" / "reports" / "E1-T1"; rd.mkdir(parents=True)
        (rd / "02-reviewer.md").write_text("---\nticket: E1-T1\nagent: reviewer\nrun: 2\nstatus: ISSUES\n---\n## What I did\nMissing null check in total()\n", encoding="utf-8")

    def test_record_summary_reads_backfill(self):
        n = oc.backfill(self.w, self.log)
        self.assertEqual(n, 1)
        self.assertEqual(oc.backfill(self.w, self.log), 0)   # idempotent
        r = oc.load(self.w)["E1-T1"]
        self.assertEqual(r["rework"], 1); self.assertEqual(r["asked"], 1)
        self.assertEqual(r["reads"], ["a.py"]); self.assertEqual(r["edits"], ["b.py"])
        self.assertEqual(r["changed"], ["b.py"])
        self.assertFalse(r["checks"]["first_ok"]); self.assertEqual(r["checks"]["failed"][0]["fp"], "abc123abc123")
        self.assertEqual(r["reviews"][0]["status"], "ISSUES"); self.assertTrue(r["reviews"][0]["fp"])
        self.assertGreater(r["cost"], 0)
        s = oc.summary(self.w)
        self.assertEqual(s["tickets"], 1); self.assertEqual(s["checks_first_pass_pct"], 0.0); self.assertEqual(s["rejected_pct"], 100.0)
        self.assertIn("1 merged tickets", oc.report_text(s))
        self.assertEqual(brain_eval.reads_by_ticket(self.w)["E1-T1"], {"a.py"})
        # the same check failure in a second ticket shows as recurring
        rec = dict(r); rec["ticket"] = "E1-T2"
        with open(self.w / oc.PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        self.assertTrue(any(x["fp"] == "abc123abc123" for x in oc.summary(self.w)["recurring"]))


class Footer(unittest.TestCase):
    def test_footer_hides_unreachable_local_server(self):
        html = (Path(oc.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("if (!ok && name !== 'claude') continue;", html)
        b = (Path(oc.__file__).parent / "dashboard" / "brain.html").read_text(encoding="utf-8")
        self.assertIn("function healthDetails", b); self.assertIn("pollOutcomes", b)


if __name__ == "__main__":
    unittest.main()


