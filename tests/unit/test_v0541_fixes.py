"""v0.54.1: resolve a write clash, reviews on a gate's branch,
evidence inside worktrees, environment-conditional skips."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agentickit import brain as B, brainlive as BL, evidence as EV, reviews as RV, testguard as TG
from agentickit.models import Event, EventType

from _support import init_repo, git


class Clash(unittest.TestCase):
    def test_detail_and_resolve(self):
        class Log:
            def __init__(self, evs):
                self.evs = evs

            def list_events_of_type(self, types, limit=0):
                return self.evs

            def get_task(self, tid):
                return type("T", (), {"title": {"a": "E1-T1: x", "b": "E1-T2: y"}[tid]})()
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            (w / ".brain" / "wiki").mkdir(parents=True)
            note = w / ".brain" / "wiki" / "api.md"
            note.write_text("final text\n", encoding="utf-8")
            evs = [Event(task_id="a", agent="coder", ts="2026-10-28T10:00:00+00:00", type=EventType.tool_called,
                         data={"tool": "Write", "input": json.dumps({"file_path": str(note), "content": "A wrote this"})}),
                   Event(task_id="b", agent="architect", ts="2026-10-28T10:03:00+00:00", type=EventType.tool_called,
                         data={"tool": "Edit", "input": json.dumps({"file_path": str(note), "old_string": "A wrote", "new_string": "B changed"})})]
            dd = BL.clash_detail(w, Log(evs), "wiki/api.md")
            self.assertEqual(dd["current"], "final text\n")
            self.assertEqual(dd["writes"][0]["content"], "A wrote this")
            self.assertEqual(dd["writes"][1]["edits"], [{"old": "A wrote", "new": "B changed"}])
            rows = [{"op": "WRITE", "path": "wiki/api.md", "agent": "coder", "ticket": "E1-T1", "task": "a", "t": "2026-10-28T10:00:00"},
                    {"op": "WRITE", "path": "wiki/api.md", "agent": "architect", "ticket": "E1-T2", "task": "b", "t": "2026-10-28T10:03:00"}]
            c = BL.open_clashes(w, rows)
            self.assertEqual(len(c), 1)
            BL.resolve_clash(w, "wiki/api.md", c[0]["t"], "merged\n")
            self.assertEqual(note.read_text(encoding="utf-8"), "merged\n")
            self.assertEqual(BL.open_clashes(w, rows), [])
            with self.assertRaises(ValueError):
                BL.resolve_clash(w, "../../etc/passwd", "t", "x")


class Misc(unittest.TestCase):
    def test_review_diff_on_gate_branch(self):
        with tempfile.TemporaryDirectory() as d:
            r = init_repo(Path(d) / "r", "main")
            git(r, "checkout", "-qb", "afk/E16-T2")
            (r / "x.py").write_text("x = 1\n", encoding="utf-8"); git(r, "add", "-A"); git(r, "commit", "-qm", "E21-T6 work")
            git(r, "checkout", "-q", "main")
            self.assertIn("error", RV.diff(r, "E21-T6", "main"))
            dd = RV.diff(r, "E21-T6", "main", branch="afk/E16-T2")
            self.assertEqual(dd["branch"], "afk/E16-T2"); self.assertEqual(len(dd["files"]), 1)

    def test_evidence_inside_worktree(self):
        e = Event(task_id="t", type=EventType.tool_called,
                  data={"tool": "Write", "input": json.dumps({"file_path": "F:/p/.agentickit/worktrees/module-admin/src/a.go"})})
        self.assertEqual(EV.from_events([e])["state"], "warn")

    def test_conditional_skip_not_weakened(self):
        self.assertEqual(TG.scan_diff('+++ b/db/x_test.go\n+\tt.Skip("INTEGRATION_DATABASE_URL not set")\n'), [])
        self.assertTrue(TG.scan_diff('+++ b/db/x_test.go\n+\tt.Skip("flaky")\n'))


if __name__ == "__main__":
    unittest.main()
