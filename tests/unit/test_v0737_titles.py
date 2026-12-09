"""v0.73.7: ticket titles stay one short line (80 chars); a long one is split by rule — first clause is the title,
the rest moves to its detail lines — when it's added, and on request for todo tickets already on the board."""
from __future__ import annotations

import unittest
from pathlib import Path

from _support import tempdir

from agentickit.backlog import TITLE_MAX, load_backlog, split_title

LONG = ("Fix order totals that ignore discount codes at checkout. Today SAVE10 on a 20.00 cart still charges "
        "\"20.00\", and stacked codes apply twice. Apply each code once, in the order entered.")


class Split(unittest.TestCase):
    def test_short_title_untouched(self):
        self.assertEqual(split_title("  Fix the   header logo "), ("Fix the header logo", []))

    def test_first_sentence_is_the_title(self):
        t, rest = split_title(LONG)
        self.assertEqual(t, "Fix order totals that ignore discount codes at checkout")
        self.assertEqual(len(rest), 2)
        self.assertTrue(rest[0].startswith("Today SAVE10"))

    def test_colon_clause(self):
        t, rest = split_title("Theme the /orders and /checkout UI: (a) the order notes scroll region "
                              "has a default scrollbar and a background that does not match the theme")
        self.assertEqual(t, "Theme the /orders and /checkout UI")
        self.assertTrue(rest[0].startswith("(a)"))

    def test_no_false_break_on_abbreviation(self):
        t, rest = split_title("Shared order lib: parse web / app / m. / embed order links to an order ID, "
                              "fetch via the orders API with a cache of six hours per order and typed errors")
        self.assertLessEqual(len(t), TITLE_MAX)
        self.assertTrue(t.endswith("…"))
        self.assertIn("m. / embed", rest[0])             # no clean break → full text kept in the detail

    def test_never_over_the_limit(self):
        for x in (LONG, "x" * 300, "word " * 60):
            self.assertLessEqual(len(split_title(x)[0]), TITLE_MAX)


class Board(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.p = Path(self._tmp.name) / "BACKLOG.md"
        self.p.write_text("# Backlog\n\n## E1 — A\n"
                          f"- E1-T1 | todo | P1 | {LONG} | deps: -\n  module: api\n  lane: main\n"
                          f"- E1-T2 | done | P1 | {LONG} | deps: -\n"
                          "- E1-T3 | todo | P1 | Short one | deps: -\n", encoding="utf-8")

    def test_add_ticket_splits(self):
        bl = load_backlog(self.p)
        tid = bl.add_ticket(LONG, epic="E1", detail=["module: web"])
        bl.save()
        t = load_backlog(self.p).get(tid)
        self.assertEqual(t.title, "Fix order totals that ignore discount codes at checkout")
        self.assertIn("Today SAVE10", t.detail)
        self.assertEqual(t.module, "web")

    def test_long_titles_lists_todo_only(self):
        self.assertEqual(load_backlog(self.p).long_titles(), ["E1-T1"])

    def test_shorten_keeps_module_and_lane(self):
        bl = load_backlog(self.p)
        self.assertEqual(bl.shorten(), ["E1-T1"])
        bl.save()
        bl = load_backlog(self.p)
        t = bl.get("E1-T1")
        self.assertEqual(t.title, "Fix order totals that ignore discount codes at checkout")
        self.assertIn("Today SAVE10", t.detail)
        self.assertEqual((t.module, t.lane), ("api", "main"))
        self.assertEqual(len(bl.get("E1-T2").title), len(LONG))   # done: left alone
        self.assertEqual(bl.get("E1-T3").title, "Short one")

    def test_shorten_skips_done_even_by_id(self):
        bl = load_backlog(self.p)
        self.assertEqual(bl.shorten(["E1-T2"]), [])


class Plan(unittest.TestCase):
    def test_docs_plan_splits_long_titles(self):
        import json, subprocess, tempfile
        from agentickit import projdocs as PD
        r = Path(tempfile.mkdtemp())
        g = lambda *a: subprocess.run(["git", "-C", str(r), *a], capture_output=True, text=True)  # noqa: E731
        g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
        (r / ".agentickit").mkdir(); (r / "CLAUDE.md").write_text("# x\n", encoding="utf-8"); g("add", "-A"); g("commit", "-qm", "b")
        plan = {"questions": [], "epics": [{"id": "E1", "name": "A"}],
                "tickets": [{"id": "E1-T1", "epic": "E1", "title": LONG, "status": "todo", "module": "api"}]}

        def run(w, line):
            (Path(w) / ".agentickit" / "bootstrap" / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            (Path(w) / ".agentickit" / "bootstrap" / "report.md").write_text("r", encoding="utf-8")
            return {}
        PD.draft(r, runner=run)
        PD.apply(r)
        t = load_backlog(r / "BACKLOG.md").tickets[0]
        self.assertEqual(t.title, "Fix order totals that ignore discount codes at checkout")
        self.assertIn("Today SAVE10", t.detail)
        self.assertEqual(t.module, "api")


if __name__ == "__main__":
    unittest.main()


class Warnings(unittest.TestCase):
    """v0.73.9: a weak prompt is flagged (never blocked): long title, no acceptance lines, one detail line."""
    def test_flags(self):
        from agentickit.backlog import Ticket, content_lines, ticket_warnings
        mk = lambda title, detail="", status="todo": Ticket(id="E1-T1", status=status, pri="P1", title=title, deps=[], detail=detail)  # noqa: E731
        self.assertEqual(ticket_warnings(mk("Short", "module: api\nlane: main")), ["no acceptance lines"])
        self.assertEqual(ticket_warnings(mk("Short", "module: api\n• one")), ["one detail line"])
        self.assertEqual(ticket_warnings(mk("Short", "• one\n• two")), [])
        self.assertEqual(ticket_warnings(mk(LONG, "• one\n• two")), ["long title"])
        self.assertEqual(ticket_warnings(mk(LONG, status="done")), [])
        self.assertEqual(content_lines("tier: light\n  kind: bug\nwhy: x"), ["why: x"])

    def test_skill_and_planner_say_it(self):
        root = Path(__file__).resolve().parents[2]
        sk = (root / "claude_templates" / "skills" / "ticket-writing" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("80 characters or less", sk)
        self.assertIn("Acceptance", sk)
        pl = (root / ".agentickit" / "agents" / "planner.yaml").read_text(encoding="utf-8")
        self.assertIn("at least 2 acceptance lines", pl)
