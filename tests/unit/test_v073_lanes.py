"""v0.73: empty auto-continue lanes say so (nothing starts that you didn't put in a lane), "fill the main lane
from the backlog" adds todo tickets in board order, and docs → plan can queue what it adds."""
from __future__ import annotations

import unittest
from pathlib import Path

from _support import FakeLog, backlog, init_repo, tempdir

from agentickit.autocontinue import AutoContinue
from agentickit.backlog import load_backlog
from agentickit.native import FleetState


class Lanes(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.root = init_repo(Path(self._tmp.name) / 'r')
        backlog(self.root, [("E1-T1", "todo", "api"), ("E1-T2", "done", "api"), ("E1-T3", "todo", "web"),
                            ("E1-T4", "blocked", "api"), ("E1-T5", "todo", "")])
        self.cfg = {"enabled": True, "hours": {"start": "00:00", "end": "00:00", "start_min": 0, "end_min": 0},
                    "lanes": {"main": [], "small": []}, "brief_rules": ".brain/auto-brief.md", "brief_dir": ".brain/briefs",
                    "poll_seconds": 0, "max_consecutive_failures": 3, "configured": True, "warnings": []}
        self.started = []
        self.log = FakeLog()
        self.ac = AutoContinue(self.log, self.root, FleetState(), cfg_fn=lambda: self.cfg,
                               backlog_fn=lambda: load_backlog(self.root / "BACKLOG.md"),
                               list_tasks_fn=lambda st: [], get_task_fn=lambda t: None,
                               start_fn=lambda *a, **k: self.started.append(a), is_live_fn=lambda t: False,
                               queue_paused_fn=lambda: False, merge_landed_fn=lambda *a, **k: False,
                               sync_board_fn=lambda t: None, gate_fn=lambda g: None, park_fn=lambda *a: None)
        self.ac._own_folder = lambda: False          # these tests: tickets share module folders (a ticket needs a module)

    def test_empty_lanes_say_so_and_start_nothing(self):
        self.ac.tick()
        self.assertEqual(self.started, [])
        notes = [n for n in self.ac.feed(0, "")["notices"] if n["kind"] == "no_lanes"]
        self.assertTrue(notes, self.ac.feed(0, ""))
        self.assertIn("starts only the tickets you put there", notes[0]["text"])
        st = self.ac.status()
        self.assertTrue(st["lanes_empty"])
        self.assertIn("no tickets in its lanes", st["state_text"])
        self.assertEqual(st["fill"], {"ids": ["E1-T1", "E1-T3"], "main": ["E1-T1", "E1-T3"], "small": [], "no_module": ["E1-T5"]})

    def test_a_folder_per_ticket_needs_no_module(self):
        # v0.80.12 (seen live, reused worktrees): "fill" left out every ticket without a `module:` line
        del self.ac._own_folder                      # the real answer: per-ticket folders are the default
        self.assertEqual(self.ac.fill_candidates()["no_module"], [])
        self.assertIn("E1-T5", self.ac.fill_candidates()["ids"])
        self.ac._own_folder = lambda: False
        self.assertEqual(self.ac.fill_candidates()["no_module"], ["E1-T5"])

    def test_fill_adds_only_candidates_in_board_order(self):
        from unittest import mock
        with mock.patch("agentickit.config_file.set_section_option") as so:
            r = self.ac.fill_lane()
        self.assertEqual(r["added"], ["E1-T1", "E1-T3"])
        so.assert_called_with(self.root, "auto_continue", "lanes", {"main": ["E1-T1", "E1-T3"], "small": []})
        with mock.patch("agentickit.config_file.set_section_option"):
            self.assertEqual(self.ac.fill_lane("main", ["E1-T2", "E1-T3", "nope"])["added"], ["E1-T3"])   # done / unknown never
        with self.assertRaises(ValueError):
            self.ac.fill_lane("side")

    def test_strip_has_the_fill_button(self):
        html = (Path(__file__).resolve().parents[2] / "src" / "agentickit" / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("fill the lanes from the backlog", html)
        self.assertIn('id="nt-lane"', html)
        self.assertIn("acFillLane('small')", html)
        self.assertIn("/api/auto-continue/fill-lane", html)


class Rule(unittest.TestCase):
    def test_lane_rule(self):
        from agentickit.backlog import decide_lane as d
        self.assertEqual(d("light", "bug", []), "small")
        self.assertEqual(d("standard", "bug", []), "main")          # a bug goes small only when it's light
        self.assertEqual(d("", "docs", []), "small")
        self.assertEqual(d("full", "docs", []), "main")
        self.assertEqual(d("light", "", ["E1-T1"]), "main")         # waits on something unfinished
        self.assertEqual(d("", "", []), "main")

    def test_add_ticket_writes_the_lane_and_keeps_yours(self):
        r = init_repo(Path(tempdir().name) / "r")
        (r / "BACKLOG.md").write_text("# B\n\n## E1 — A\n- E1-T1 | todo | P1 | x | deps: -\n", encoding="utf-8")
        def add(*a, **k):   # one add per load, as the routes do
            bl = load_backlog(r / "BACKLOG.md"); tid = bl.add_ticket(*a, **k); bl.save(); return tid
        a = add("fix typo", detail=["tier: light", "kind: bug"])
        b = add("big", detail=["tier: standard"])
        c = add("docs", detail=["kind: docs", "lane: main"])
        e = add("after", detail=["tier: light"], deps=["E1-T1"])
        bl = load_backlog(r / "BACKLOG.md")
        self.assertEqual([bl.get(x).lane for x in (a, b, c, e)], ["small", "main", "main", "main"])
        self.assertEqual(bl.get(a).tier, "light")

    def test_queue_new_only_when_on(self):
        from agentickit.config_file import auto_continue_settings, set_section_option
        r = init_repo(Path(tempdir().name) / "r")
        (r / ".agentickit").mkdir()
        (r / "BACKLOG.md").write_text("# B\n", encoding="utf-8")
        bl = load_backlog(r / "BACKLOG.md"); bl.add_ticket("one", detail=["tier: light"]); bl.save()
        self.assertEqual(auto_continue_settings(r)["lanes"], {"main": [], "small": []})
        set_section_option(r, "auto_continue", "queue_new", True)
        bl = load_backlog(r / "BACKLOG.md"); t2 = bl.add_ticket("two", detail=["tier: light"]); bl.save()
        bl = load_backlog(r / "BACKLOG.md"); t3 = bl.add_ticket("three"); bl.save()
        self.assertEqual(auto_continue_settings(r)["lanes"], {"main": [t3], "small": [t2]})


class Queue(unittest.TestCase):
    def test_apply_can_queue_the_new_tickets(self):
        import json
        import subprocess
        import tempfile
        from agentickit import projdocs as PD
        from agentickit.config_file import auto_continue_settings
        r = Path(tempfile.mkdtemp())
        g = lambda *a: subprocess.run(["git", "-C", str(r), *a], capture_output=True, text=True)  # noqa: E731
        g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
        (r / ".agentickit").mkdir(); (r / "CLAUDE.md").write_text("# x\n", encoding="utf-8"); g("add", "-A"); g("commit", "-qm", "b")
        plan = {"questions": [], "epics": [{"id": "E1", "name": "A"}],
                "tickets": [{"id": "E1-T1", "epic": "E1", "title": "one", "status": "todo", "module": "api"},
                            {"id": "E1-T2", "epic": "E1", "title": "two", "status": "done", "module": "api"},
                            {"id": "E1-T3", "epic": "E1", "title": "three", "status": "todo", "module": "api", "tier": "light", "deps": ["E1-T2"]},
                            {"id": "E1-T4", "epic": "E1", "title": "four", "status": "todo", "module": "web", "kind": "docs", "deps": ["E1-T1"]}]}

        def run(w, line):
            (Path(w) / ".agentickit" / "bootstrap" / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            (Path(w) / ".agentickit" / "bootstrap" / "report.md").write_text("r", encoding="utf-8")
            return {}
        PD.draft(r, runner=run)
        res = PD.apply(r, queue=True)
        self.assertEqual(res["queued"], ["E1-T1", "E1-T3", "E1-T4"])
        self.assertEqual(auto_continue_settings(r)["lanes"], {"main": ["E1-T1", "E1-T4"], "small": ["E1-T3"]})   # T3: light, its dep done
        bl = load_backlog(r / "BACKLOG.md")
        self.assertEqual((bl.get("E1-T3").lane, bl.get("E1-T4").lane), ("small", "main"))        # T4 waits on T1


class WatchNew(Lanes):
    """v0.73.6: tickets that appear on the board later join their lane when queue_new is on; agent-added ones only
    with queue_agent too. What's on the board at the first look is never "new"."""

    def _lanes(self):
        from agentickit.config_file import auto_continue_settings
        return auto_continue_settings(self.root)["lanes"]

    def _add(self, *rows):
        backlog(self.root, [("E1-T1", "todo", "api"), ("E1-T2", "done", "api"), ("E1-T3", "todo", "web"),
                            ("E1-T4", "blocked", "api"), ("E1-T5", "todo", ""), *rows])

    def test_first_look_queues_nothing(self):
        self.assertEqual(self.ac.watch_new({"queue_new": True}), [])
        self.assertEqual(self._lanes(), {"main": [], "small": []})

    def test_hand_added_ticket_queued_only_when_on(self):
        self.ac.watch_new({})
        self._add(("E1-T6", "todo", "api"))
        self.assertEqual(self.ac.watch_new({"queue_new": False}), [])
        self._add(("E1-T6", "todo", "api"), ("E1-T7", "todo", "web"), ("E1-T8", "todo", ""))
        self.assertEqual(self.ac.watch_new({"queue_new": True}), ["E1-T7"])   # T6 was seen while off; T8 has no module
        self.assertIn("E1-T7", self._lanes()["main"] + self._lanes()["small"])

    def test_agent_added_needs_queue_agent(self):
        self.ac.watch_new({})
        self._add(("E1-T6", "todo", "api"))
        self.assertEqual(self.ac.note_agent_edit(), ["E1-T6"])
        self.assertEqual(self.ac.watch_new({"queue_new": True}), [])
        self._add(("E1-T6", "todo", "api"), ("E1-T7", "todo", "web"))
        self.ac.note_agent_edit()
        self.assertEqual(self.ac.watch_new({"queue_new": True, "queue_agent": True}), ["E1-T7"])

    def test_worktree_copy_counts_as_agent(self):
        self.ac.watch_new({})
        wt = Path(self._tmp.name) / "wt"
        wt.mkdir()
        (wt / "BACKLOG.md").write_text((self.root / "BACKLOG.md").read_text(encoding="utf-8"), encoding="utf-8")
        self._add(("E1-T6", "todo", "api"))
        (wt / "BACKLOG.md").write_text((self.root / "BACKLOG.md").read_text(encoding="utf-8"), encoding="utf-8")
        self.assertEqual(self.ac.note_agent_edit(wt / "BACKLOG.md"), ["E1-T6"])
        self.assertEqual(self.ac.watch_new({"queue_new": True}), [])

    def test_set_persists_both_switches(self):
        from agentickit.config_file import auto_continue_settings
        self.ac.set({"queue_new": True, "queue_agent": True})
        ac = auto_continue_settings(self.root)
        self.assertTrue(ac["queue_new"] and ac["queue_agent"])


if __name__ == "__main__":
    unittest.main()


class Overlap(unittest.TestCase):
    def test_combined_modules_overlap(self):
        from agentickit.autocontinue import module_parts, _holder
        self.assertEqual(module_parts("backend+frontend"), {"backend", "frontend"})
        self.assertEqual(_holder("backend+frontend", {"backend": "E1-T1"}), "E1-T1")
        self.assertEqual(_holder("frontend", {"backend+frontend": "E1-T2"}), "E1-T2")
        self.assertEqual(_holder("admin", {"backend+frontend": "E1-T2"}), "")

    def test_report_joins_outcomes(self):
        import json
        from agentickit.autocontinue import _log_overlap, overlap_report
        r = init_repo(Path(tempdir().name) / "r"); (r / ".agentickit").mkdir()
        for t in ("E1-T1", "E1-T2", "E1-T3"):
            _log_overlap(r, {"ticket": t, "lane": "small", "alongside": [{"ticket": "E9-T1", "module": "api"}]})
        (r / ".agentickit" / "outcomes.jsonl").write_text(
            json.dumps({"ticket": "E1-T1", "rework": 0}) + "\n" + json.dumps({"ticket": "E1-T2", "rework": 2}) + "\n", encoding="utf-8")
        o = overlap_report(r)
        self.assertEqual((o["together"], o["clean"], o["reworked"], o["open"]), (3, 1, 1, 1))

    def test_eligible_refuses_an_overlapping_module(self):
        from agentickit.autocontinue import AutoContinue
        from agentickit.native import FleetState
        tmp = tempdir(); root = init_repo(Path(tmp.name) / "r")
        backlog(root, [("E1-T1", "todo", "backend"), ("E1-T2", "todo", "backend+frontend")])
        cfg = {"lanes": {"main": ["E1-T1"], "small": ["E1-T2"]}}
        ac = AutoContinue(FakeLog(), root, FleetState(), cfg_fn=lambda: cfg, backlog_fn=lambda: load_backlog(root / "BACKLOG.md"),
                          list_tasks_fn=lambda st: [], get_task_fn=lambda t: None, start_fn=None, is_live_fn=lambda t: False,
                          queue_paused_fn=lambda: False, merge_landed_fn=lambda *a, **k: False, sync_board_fn=lambda t: None,
                          gate_fn=lambda g: None, park_fn=lambda *a: None)
        ok, why, _ = ac._eligible("E1-T2", cfg, load_backlog(root / "BACKLOG.md"), {"main": None, "small": None}, {"backend": "E1-T1"})
        self.assertFalse(ok); self.assertIn("busy (E1-T1)", why)
