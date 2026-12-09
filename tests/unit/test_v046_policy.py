"""v0.46 policies: never_touch (guard), human_merge (merge check), day / ticket caps, the rules list."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from agentickit import policy, hooks
from agentickit.events import EventLog
from agentickit.models import Event, EventType, Task


def _w(cfg: str):
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


CFG = "policy:\n  never_touch: ['.env*', 'migrations/']\n  human_merge: ['src/payments/**']\n  day_usd: 1.0\n  ticket_usd: 0.5\n"


class Policy(unittest.TestCase):
    def test_match(self):
        self.assertEqual(policy.match(["migrations/"], "migrations/0001.sql"), "migrations/")
        self.assertEqual(policy.match([".env*"], "config/.env.local"), ".env*")
        self.assertEqual(policy.match(["src/payments/**"], "src/payments/stripe/a.py"), "src/payments/**")
        self.assertEqual(policy.match(["src/payments/**"], "src/pay.py"), "")

    def test_guard_refuses_never_touch(self):
        w = _w(CFG)
        d, why = hooks.guard("t", {"tool_name": "Edit", "tool_input": {"file_path": str(w / "migrations" / "0002.sql"), "new_string": "x"}},
                             {"cwd": str(w)}, w, [])
        self.assertEqual(d, "deny"); self.assertIn("never_touch", why)
        d, _ = hooks.guard("t", {"tool_name": "Edit", "tool_input": {"file_path": str(w / "src" / "a.py"), "new_string": "x"}},
                           {"cwd": str(w)}, w, [])
        self.assertEqual(d, "allow")

    @unittest.skipUnless(shutil.which("git"), "git")
    def test_merge_holds(self):
        w = _w(CFG)
        g = lambda *a: subprocess.run(["git", "-C", str(w), *a], capture_output=True, text=True)
        g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
        (w / "a.txt").write_text("1"); g("add", "a.txt"); g("commit", "-qm", "i")
        g("checkout", "-qb", "afk/x"); (w / "src" / "payments").mkdir(parents=True); (w / "src" / "payments" / "p.py").write_text("x")
        g("add", "src"); g("commit", "-qm", "pay")
        g("checkout", "-q", "main")
        self.assertEqual(policy.merge_holds(w, str(w), "afk/x"), ["src/payments/p.py (src/payments/**)"])

    def test_caps_and_rules(self):
        w = _w(CFG)
        log = EventLog(w / ".agentickit" / "events.db")
        t = Task(title="E1-T1 x", initial_agent="manager", initial_prompt="x"); log.upsert_task(t)
        self.assertEqual(policy.start_refusal(w, log, "E1-T1"), "")
        log.append(Event(task_id=t.id, agent="coder", type=EventType.agent_turn, data={"model": "claude-sonnet-5-5", "in": 100000, "out": 30000}))
        why = policy.start_refusal(w, log, "E1-T1")
        self.assertIn("ticket_usd", why)
        log.append(Event(task_id="other", agent="coder", type=EventType.agent_turn, data={"model": "claude-opus-5-5", "in": 400000, "out": 60000}))
        self.assertIn("day_usd", policy.start_refusal(w, log, "E2-T1"))
        rs = policy.rules(w)
        srcs = {r["source"] for r in rs}
        self.assertTrue({"policy.never_touch", "policy.human_merge", "policy.day_usd", "policy.ticket_usd", "built in"} <= srcs)
        self.assertTrue(any("auto-merge" in r["rule"] for r in rs))


if __name__ == "__main__":
    unittest.main()
