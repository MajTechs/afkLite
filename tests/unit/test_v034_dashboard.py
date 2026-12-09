"""v0.34: tickets from the dashboard, per-ticket effort, dashboard chat (ask a model / message a run)."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from agentickit import chat, router
from agentickit.backlog import load_backlog
from agentickit.model_routing import effort_up

BL = """# Backlog

## E1 — Things
- E1-T1 | done | P1 | First | deps: -
  module: app
- E1-T2 | todo | P2 | Second | deps: E1-T1

## E2 — Other
- E2-T1 | todo | P1 | Third | deps: -
"""


def _wd(text=BL):
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    (w / "BACKLOG.md").write_text(text, encoding="utf-8")
    return w


class AddTicket(unittest.TestCase):
    def test_append_to_epic_and_parse_back(self):
        w = _wd()
        bl = load_backlog(w / "BACKLOG.md")
        tid = bl.add_ticket("Export | CSV", epic="E1", pri="p0", deps=["E1-T2"], detail=["module: web", "tier: light", "effort: +1", "- rows per outage"])
        bl.save()
        self.assertEqual(tid, "E1-T3")
        t = load_backlog(w / "BACKLOG.md").get("E1-T3")
        self.assertEqual((t.status, t.pri, t.title, t.deps, t.epic, t.module), ("todo", "P0", "Export / CSV", ["E1-T2"], "E1", "web"))
        self.assertIn("tier: light", t.detail); self.assertIn("• rows per outage", t.detail)
        lines = (w / "BACKLOG.md").read_text(encoding="utf-8").splitlines()
        self.assertLess(lines.index("- E1-T3 | todo | P0 | Export / CSV | deps: E1-T2"), lines.index("## E2 — Other"))
        self.assertEqual(load_backlog(w / "BACKLOG.md").get("E2-T1").title, "Third")   # neighbours untouched

    def test_new_epic_created(self):
        w = _wd()
        bl = load_backlog(w / "BACKLOG.md")
        self.assertEqual(bl.add_ticket("Ad hoc"), "ADHOC-T1"); bl.save()
        bl = load_backlog(w / "BACKLOG.md")
        self.assertEqual(bl.add_ticket("Again"), "ADHOC-T2"); bl.save()
        self.assertEqual([t.id for t in load_backlog(w / "BACKLOG.md").tickets if t.epic == "ADHOC"], ["ADHOC-T1", "ADHOC-T2"])
        with self.assertRaises(ValueError):
            load_backlog(w / "BACKLOG.md").add_ticket("  ")


class Effort(unittest.TestCase):
    def test_ticket_effort_line_shifts(self):
        w = _wd(BL + "- E2-T2 | todo | P1 | Tuned | deps: -\n  tier: standard\n  effort: +2\n- E2-T3 | todo | P1 | Lighter | deps: -\n  tier: light\n  effort: -1\n")
        self.assertEqual(router.decide(w, "E2-T2", record=False)["effort_shift"], 2)
        self.assertEqual(router.decide(w, "E2-T3", record=False)["effort_shift"], -1)
        self.assertEqual(effort_up("medium", -1), "low"); self.assertEqual(effort_up("low", -1), "low"); self.assertEqual(effort_up("medium", 1), "high")


class Chat(unittest.TestCase):
    def test_ask_keeps_the_session_and_cost(self):
        w = _wd()
        seen = []

        async def runner(cmd):
            seen.append(cmd)
            return json.dumps({"result": f"answer {len(seen)}", "total_cost_usd": 0.01, "session_id": "s1"})
        r1 = asyncio.run(chat.ask(w, "where is the router?", "sonnet", runner=runner))
        self.assertEqual(r1["a"], "answer 1"); self.assertFalse(r1["error"])
        self.assertIn("Read,Grep,Glob", seen[0]); self.assertNotIn("--resume", seen[0])
        r2 = asyncio.run(chat.ask(w, "and the tests?", "sonnet", conv=r1["conv"], runner=runner))
        self.assertEqual(r2["conv"], r1["conv"]); self.assertIn("--resume", seen[1])
        asyncio.run(chat.ask(w, "switch", "haiku", conv=r1["conv"], runner=runner))   # new model: no resume, gist in the prompt
        self.assertNotIn("--resume", seen[2]); self.assertIn("Earlier in this conversation", seen[2][2])
        c = chat.conversations(w)[0]
        self.assertEqual((c["n"], c["cost"]), (3, 0.03))
        self.assertEqual(asyncio.run(chat.ask(w, "  ", runner=runner)), {"error": "empty message"})

    def test_inbox(self):
        chat.post("t-x", "use the existing helper")
        chat.post("t-x", "then stop")
        self.assertEqual(len(chat.pending("t-x")), 2)
        msgs = chat.take("t-x")
        self.assertEqual(chat.take("t-x"), [])
        ctx = chat.as_context(msgs)
        self.assertIn("MESSAGE FROM THE PROJECT OWNER", ctx); self.assertIn("- then stop", ctx)


if __name__ == "__main__":
    unittest.main()
