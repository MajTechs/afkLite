"""v0.73.11: a run stays on the fleet while the kit finishes it (kit stages, checks, merge) — it used to vanish when the
manager session ended, so live_runs said 0 mid-run; a server a run left in its worktree is stopped when it ends."""
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from agentickit.native import SERVER_RULE, FleetState


class PostRun(unittest.TestCase):
    def test_stays_with_its_phase(self):
        f = FleetState()
        f.start("t1", "web", "/x")
        f.post_run("t1", "kit stage: ux-reviewer", "ux-reviewer")
        snap = f.snapshot()
        self.assertEqual(len(snap), 1)
        self.assertTrue(snap[0]["post_run"])
        self.assertEqual(snap[0]["in_flight"]["tool"], "kit stage: ux-reviewer")
        self.assertFalse(snap[0]["thinking"])
        f.stop("t1")
        self.assertEqual(f.snapshot(), [])

    def test_unknown_run_is_a_no_op(self):
        f = FleetState()
        f.post_run("nope")
        self.assertEqual(f.snapshot(), [])


class Leftovers(unittest.TestCase):
    def test_stops_a_process_in_the_worktree_only(self):
        from agentickit.leftovers import find_leftovers, stop_leftovers
        root = Path(tempfile.mkdtemp())
        wt = root / ".agentickit" / "worktrees" / "ticket-x"
        wt.mkdir(parents=True)
        other = root / "frontend"
        other.mkdir()
        a = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=str(wt))
        b = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=str(other))
        try:
            time.sleep(0.5)
            self.assertIn(a.pid, [p.pid for p in find_leftovers(wt)])
            self.assertNotIn(b.pid, [p.pid for p in find_leftovers(wt)])
            self.assertEqual(find_leftovers(root), [])            # never outside a kit worktree
            names = stop_leftovers(wt)
            self.assertGreaterEqual(len(names), 1)   # a Windows venv python is a launcher + the real one: both go
            a.wait(timeout=10)
            self.assertIsNone(b.poll())
        finally:
            for p in (a, b):
                try:
                    p.kill()
                except Exception:
                    pass


class Rule(unittest.TestCase):
    def test_server_rule_in_templates(self):
        root = Path(__file__).resolve().parents[2]
        for a in ("coder", "qa", "ux-reviewer", "reviewer", "test-writer"):
            self.assertIn("curl --max-time 10", (root / "claude_templates" / "agents" / f"{a}.md").read_text(encoding="utf-8"), a)
        self.assertIn("background", SERVER_RULE)


if __name__ == "__main__":
    unittest.main()
