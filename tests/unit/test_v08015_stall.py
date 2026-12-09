"""v0.80.15: a stopped queue says why and what to do (one line, one alert, a reminder); a loose file the merge doesn't
touch no longer holds it; a parked ticket lends its folder; the lanes can keep themselves filled."""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from _support import KitRepo, backlog, commit, git, init_repo, tempdir, write

from agentickit import notify, pool, stall

AC = {"settings": {"enabled": True, "hours": {"start": "09:00", "end": "21:00"}, "lanes": {"main": ["A-1"], "small": []}},
      "state": "active", "skipped": [], "next": {"main": None, "small": None}, "fill": {"ids": []}, "local_time": "12:00"}


def ac(**kw):
    d = {**AC, **kw}
    return d


class Diagnose(unittest.TestCase):
    def test_not_a_stop(self):
        self.assertIsNone(stall.diagnose(live_runs=1, left=5, ac=ac()))
        self.assertIsNone(stall.diagnose(live_runs=0, left=0, ac=ac()))
        self.assertIsNone(stall.diagnose(live_runs=0, left=5, ac=ac(settings={**AC["settings"], "enabled": False})))

    def test_one_cause_and_one_next_step(self):
        d = stall.diagnose(live_runs=0, left=5, ac=ac(fill={"ids": ["B-1", "B-2"]}))
        self.assertEqual((d["key"], d["action"]["kind"]), ("lanes", "fill")); self.assertIn("B-1", d["text"])
        d = stall.diagnose(live_runs=0, left=5, ac=ac(), queue={"paused": True, "by": "plan", "until": "2026-11-12 16:00"})
        self.assertEqual(d["key"], "plan"); self.assertIn("16:00", d["text"])
        d = stall.diagnose(live_runs=0, left=5, ac=ac(), queue={"paused": True, "by": ""})
        self.assertEqual((d["key"], d["action"]["kind"]), ("paused", "resume_queue"))
        d = stall.diagnose(live_runs=0, left=5, ac=ac(state="stopped", stopped_reason="3 runs failed in a row"))
        self.assertEqual((d["key"], d["action"]["kind"]), ("stopped", "resume_ac")); self.assertIn("3 runs failed", d["text"])
        d = stall.diagnose(live_runs=0, left=5, ac=ac(state="waiting_hours"))
        self.assertEqual(d["key"], "hours")
        sk = [{"id": "A-1", "lane": "main", "reason": "waits: no reused worktree is free (pool-1: A-0 has unfinished work)"}]
        d = stall.diagnose(live_runs=0, left=5, ac=ac(skipped=sk), gates=[{"ticket": "A-0"}])
        self.assertEqual((d["key"], d["action"]["kind"]), ("folders", "needs")); self.assertIn("A-0", d["also"][0])
        d = stall.diagnose(live_runs=0, left=5, ac=ac(skipped=[{"id": "A-1", "reason": "deps not done: A-0 (blocked)"}]), questions=[{"ticket": "A-0"}])
        self.assertEqual(d["key"], "you")
        d = stall.diagnose(live_runs=0, left=2, ac=ac(), gates=[{"ticket": "A-1"}])
        self.assertEqual(d["key"], "you")

    def test_a_blocked_ticket_is_named_with_what_depends_on_it(self):
        sk = [{"id": "R-26", "reason": "board status blocked"}, {"id": "R-37", "reason": "deps not done: R-26 (blocked)"}]
        d = stall.diagnose(live_runs=0, left=5, ac=ac(skipped=sk), questions=[{"ticket": "R-24"}])
        self.assertEqual(d["key"], "blocked"); self.assertEqual(d["title"], "R-26 is blocked")
        self.assertIn("R-37 wait on it", d["text"]); self.assertIn("back to todo", d["next"])

    def test_the_dashboard_line_calls_helpers_that_exist(self):
        html = (Path(stall.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        i = html.index("async function refreshStall()"); block = html[i:i + 2600]
        self.assertIn("apiGet('/api/stall')", block)
        self.assertLess(html.index('id="stall-line"'), html.index('<main id="deck">'))    # seen live: inside the deck it hid in calm view
        for fn in ("apiGet", "apiPost", "openDock", "acFillLane", "acResume", "openSettings", "refreshAutocont", "toast"):
            self.assertRegex(html, r"(async )?function " + fn + r"\(")       # seen live: `api(` did not exist and the line never showed

    def test_a_waiting_merge_reads_as_one(self):
        sk = [{"id": "S-4", "reason": "board status in_progress with no live run (set it back to todo to restart it)"}]
        d = stall.diagnose(live_runs=0, left=3, ac=ac(skipped=sk), gates=[{"ticket": "S-4"}])
        self.assertIn("S-4: its merge card waits for you", d["text"]); self.assertNotIn("no live run", d["text"])

    def test_a_tool_that_is_off_needs_you_not_patience(self):
        sk = [{"id": "S-2", "reason": "waits: coder is routed to Cursor, but CLI agents are off for this project — the ticket waits until you turn them on"}]
        d = stall.diagnose(live_runs=0, left=3, ac=ac(skipped=sk))
        self.assertEqual((d["key"], d["action"]["kind"]), ("tool", "providers")); self.assertIn("Turn it on", d["next"])
        sk = [{"id": "S-2", "reason": "waits: Cursor hit its plan limit — the ticket waits and starts again after the reset"}]
        self.assertEqual(stall.diagnose(live_runs=0, left=3, ac=ac(skipped=sk))["key"], "waiting")

    def test_one_alert_then_a_reminder_then_moving(self):
        w = stall.Watch(after_s=600, remind_s=3 * 3600)
        d = {"key": "lanes", "title": "the lanes are empty", "text": "t", "next": "n", "action": {}, "also": []}
        self.assertEqual(w.tick(d, 1000)[0], "")                    # too soon
        what, p = w.tick(d, 1000 + 601)
        self.assertEqual(what, "stalled"); self.assertEqual(p["minutes"], 10); self.assertFalse(p["reminder"])
        self.assertEqual(w.tick(d, 1000 + 900)[0], "")              # not one per check
        what, p = w.tick(d, 1000 + 601 + 3 * 3600)
        self.assertEqual(what, "stalled"); self.assertTrue(p["reminder"])
        what, _ = w.tick({**d, "key": "you"}, 1000 + 601 + 3 * 3600 + 60)
        self.assertEqual(what, "stalled")                           # another cause: said at once
        self.assertEqual(w.tick(None, 99999)[0], "moving")
        self.assertEqual(w.tick(None, 99999)[0], "")

    def test_the_alert_reads_as_cause_and_next_step(self):
        k, _, title, body = notify.message("queue.stalled", {"title": "the lanes are empty", "text": "2 more could run.", "next": "Fill the lanes.",
                                                              "minutes": 135, "also": ["1 merge card(s) wait for you: A-1"]}, "stall")
        self.assertEqual(k, "stuck"); self.assertEqual(title, "Stopped 2 h 15 min: the lanes are empty")
        self.assertIn("Next: Fill the lanes.", body); self.assertIn("A-1", body)


class HoldsClear(unittest.TestCase):
    def test_a_tool_wait_ends_when_no_role_runs_on_that_tool_any_more(self):
        # seen live: "…or take the role off it" — taking it off left the ticket waiting for ever
        from agentickit import holds
        w = Path(tempfile.mkdtemp())
        write(w / ".agentickit" / "config.yaml", "cli_agents:\n  enabled: false\n  default:\n    tool: cursor\n")
        h = {"kind": "tool_off", "tool": "cursor", "auto": True, "reason": "coder is routed to Cursor, but CLI agents are off for this project"}
        self.assertFalse(holds.cleared(w, "S-1", h))                       # still routed, still off
        write(w / ".agentickit" / "config.yaml", "cli_agents:\n  enabled: false\n  default: {}\n")
        self.assertTrue(holds.cleared(w, "S-1", h))
        self.assertFalse(holds.cleared(w, "S-1", {"kind": "tool_off", "tool": "cursor", "auto": True, "reason": "this ticket was started on Cursor, which is turned off"}))


class LooseFiles(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()

    def tearDown(self):
        self.kit.close(); self._tmp.cleanup()

    def _checkout_check(self, k):
        d = k.merges._details("integration", str(k.repo), k.branch, k.ticket)
        return d, next(c for c in k.merges._checks("integration", str(k.repo), k.branch, k.ticket, d) if c["id"] == "checkout")

    def test_a_loose_file_the_merge_does_not_touch_is_not_in_its_way(self):
        self.kit = k = KitRepo(Path(self._tmp.name), auto_merge=True)
        commit(k.repo, "base", {"art/model.meta": "guid: 1\n", "src/app.py": "print(1)\n"})
        git(k.wt, "merge", "-q", "dev")
        k.work({"docs/notes.md": "docs\n"}, ["- code | PASS | {sha} | green", "- review | PASS | {sha} | read"])
        write(k.repo / "art" / "model.meta", "guid: 1\nrewritten by the editor\n")
        d, c = self._checkout_check(k)
        self.assertEqual(d["dirty"], []); self.assertEqual(d["loose"], ["art/model.meta"])
        self.assertTrue(c["ok"], c); self.assertIn("not touched by this merge", c["detail"])
        k.complete()
        self.assertTrue(k.merged())                                           # merged past it
        self.assertIn("rewritten by the editor", (k.repo / "art" / "model.meta").read_text())

    def test_a_file_the_merge_also_changes_still_holds_it_and_says_what_to_do(self):
        self.kit = k = KitRepo(Path(self._tmp.name), auto_merge=True)
        commit(k.repo, "base", {"src/app.py": "print(1)\n"})
        git(k.wt, "merge", "-q", "dev")
        k.work({"src/app.py": "print(2)\n"}, ["- code | PASS | {sha} | green", "- review | PASS | {sha} | read"])
        write(k.repo / "src" / "app.py", "print(1)\n# your edit\n")
        d, c = self._checkout_check(k)
        self.assertEqual(d["dirty"], ["src/app.py"]); self.assertFalse(c["ok"])
        self.assertIn("src/app.py", c["detail"]); self.assertIn("Commit or discard", c["detail"])


def _pool_repo(statuses):
    w = init_repo(Path(tempfile.mkdtemp()) / "r", "main")
    write(w / ".gitignore", ".agentickit/\n"); git(w, "add", "."); git(w, "commit", "-qm", "ignore")
    write(w / ".agentickit" / "config.yaml", "worktree:\n  mode: reused\n  pool_size: 1\n")
    backlog(w, [(t, s, "") for t, s in statuses])
    return w


class LendParked(unittest.TestCase):
    def test_a_parked_ticket_with_committed_work_lends_its_folder(self):
        w = _pool_repo([("G-1", "blocked"), ("G-2", "todo")])
        p, _ = pool.acquire(w, "G-1", "main")
        commit(p, "G-1: work", {"a.txt": "a\n"})
        pool.run_ended(w, "G-1")
        self.assertEqual(pool.can_take(w, "G-2"), (True, ""))
        p2, note = pool.acquire(w, "G-2", "main")
        self.assertEqual(p2, p); self.assertIn("lent", note)
        self.assertEqual(git(p, "rev-parse", "--abbrev-ref", "HEAD"), "afk/G-2")
        self.assertTrue(git(w, "rev-parse", "--verify", "afk/G-1"))           # its commits kept their name
        pool.run_ended(w, "G-2")

    def test_not_lent_when_work_is_uncommitted_or_the_ticket_runs_again_by_itself(self):
        w = _pool_repo([("G-1", "blocked"), ("G-2", "todo")])
        p, _ = pool.acquire(w, "G-1", "main")
        commit(p, "G-1: work", {"a.txt": "a\n"}); (p / "a.txt").write_text("a\nnot committed\n")
        pool.run_ended(w, "G-1")
        self.assertFalse(pool.can_take(w, "G-2")[0])
        with self.assertRaises(pool.Busy):
            pool.acquire(w, "G-2", "main")
        w = _pool_repo([("G-1", "handoff"), ("G-2", "todo")])
        p, _ = pool.acquire(w, "G-1", "main"); commit(p, "G-1: work", {"a.txt": "a\n"}); pool.run_ended(w, "G-1")
        self.assertFalse(pool.can_take(w, "G-2")[0])                          # a handoff runs again: it keeps its folder

    def test_the_switch_turns_it_off(self):
        w = _pool_repo([("G-1", "blocked"), ("G-2", "todo")])
        write(w / ".agentickit" / "config.yaml", "worktree:\n  mode: reused\n  pool_size: 1\n  lend_parked: false\n")
        p, _ = pool.acquire(w, "G-1", "main"); commit(p, "G-1: work", {"a.txt": "a\n"}); pool.run_ended(w, "G-1")
        self.assertFalse(pool.can_take(w, "G-2")[0])


class KeepFilled(unittest.TestCase):
    def setUp(self):
        from _support import FakeLog
        from agentickit.autocontinue import AutoContinue
        from agentickit.backlog import load_backlog
        from agentickit.native import FleetState
        self._tmp = tempdir()
        self.root = init_repo(Path(self._tmp.name) / "r")
        backlog(self.root, [("E1-T1", "done", ""), ("E1-T2", "todo", ""), ("E1-T3", "todo", ""), ("E1-T4", "todo", ""),
                            ("E1-T5", "todo", ""), ("E1-T6", "todo", "")])
        self.cfg = {"enabled": True, "hours": {"start": "00:00", "end": "00:00", "start_min": 0, "end_min": 0},
                    "lanes": {"main": ["E1-T1"], "small": []}, "brief_rules": ".brain/auto-brief.md", "brief_dir": ".brain/briefs",
                    "poll_seconds": 0, "max_consecutive_failures": 3, "configured": True, "warnings": [],
                    "auto_fill": True, "auto_fill_daily": 4}
        self.ac = AutoContinue(FakeLog(), self.root, FleetState(), cfg_fn=lambda: self.cfg,
                               backlog_fn=lambda: load_backlog(self.root / "BACKLOG.md"),
                               list_tasks_fn=lambda st: [], get_task_fn=lambda t: None,
                               start_fn=lambda *a, **k: None, is_live_fn=lambda t: False,
                               queue_paused_fn=lambda: False, merge_landed_fn=lambda *a, **k: False,
                               sync_board_fn=lambda t: None, gate_fn=lambda g: None, park_fn=lambda *a: None)
        # fill_lane writes the config file; mirror it into the cfg this test hands out
        real = self.ac.fill_lane
        def fill(lane="both", ids=None):
            r = real(lane, ids); self.cfg["lanes"] = {"main": list(r["lanes"]["main"]), "small": list(r["lanes"]["small"])}; return r
        self.ac.fill_lane = fill

    def tearDown(self):
        self._tmp.cleanup()

    def test_dry_lanes_fill_themselves_three_at_a_time_up_to_the_daily_limit(self):
        self.assertTrue(self.ac._lanes_dry(self.cfg))
        self.assertTrue(self.ac._auto_fill(self.cfg))
        self.assertEqual(self.cfg["lanes"]["main"], ["E1-T1", "E1-T2", "E1-T3", "E1-T4"])
        self.assertFalse(self.ac._lanes_dry(self.cfg))
        self.cfg["lanes"] = {"main": [], "small": []}
        self.assertTrue(self.ac._auto_fill(self.cfg))
        self.assertEqual(len(self.cfg["lanes"]["main"]), 1)                    # 4 a day: one was left
        self.assertFalse(self.ac._auto_fill(self.cfg))                         # the limit is used

    def test_a_ticket_that_asked_you_something_waits_for_the_answer(self):
        from agentickit.backlog import load_backlog
        bl = load_backlog(self.root / "BACKLOG.md")
        self.assertTrue(self.ac._eligible("E1-T2", self.cfg, bl, {"main": None, "small": None}, {})[0])
        self.ac.questions_fn = lambda: {"E1-T2"}
        ok, why, _ = self.ac._eligible("E1-T2", self.cfg, bl, {"main": None, "small": None}, {})
        self.assertFalse(ok); self.assertIn("waits for your answer", why)
        d = stall.diagnose(live_runs=0, left=3, ac=ac(skipped=[{"id": "E1-T1", "reason": "done"}, {"id": "E1-T2", "reason": why}]))
        self.assertEqual(d["key"], "answer"); self.assertNotIn("E1-T1", d["text"])

    def test_a_merge_sent_back_to_its_branch_is_resumed_not_parked(self):
        from types import SimpleNamespace
        parked = []
        self.ac._park = lambda tid, task_id, why, card=True: parked.append((tid, why))
        task = SimpleNamespace(artifacts={"result": {"merge": {"failed": "rework", "error": "you rejected the merge with this note — X"}}})
        self.ac.get_task_fn = lambda tid: task
        self.ac.state["pending_merge"] = {"t1": {"ticket": "E1-T2", "gate": "g1"}}
        self.ac._mark_started = lambda *a: None
        (self.root / "BACKLOG.md").write_text((self.root / "BACKLOG.md").read_text().replace("E1-T2 | todo", "E1-T2 | handoff"))
        self.ac._check_pending()
        self.assertEqual(parked, []); self.assertEqual(self.ac.state["pending_merge"], {})
        self.ac.state["pending_merge"] = {"t1": {"ticket": "E1-T2", "gate": "g1"}}
        (self.root / "BACKLOG.md").write_text((self.root / "BACKLOG.md").read_text().replace("E1-T2 | handoff", "E1-T2 | blocked"))
        self.ac._check_pending()
        self.assertEqual(len(parked), 1)                                          # blocked (no note): parked as before

    def test_off_unless_you_turn_it_on(self):
        from agentickit.config_file import auto_continue_settings
        s = auto_continue_settings(self.root)
        self.assertFalse(s["auto_fill"]); self.assertEqual(s["auto_fill_daily"], 10)


if __name__ == "__main__":
    unittest.main()
