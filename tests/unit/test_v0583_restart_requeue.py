"""v0.58.3: a run a daemon restart cut off goes back to todo and auto-continue HOLDS with one "resume?" card (a
restart may be you stopping the fleet on purpose), and the ticket's brief keeps one restart note (not a pile) that
does not read as "already done"."""
from __future__ import annotations

import unittest
from pathlib import Path

from _support import tempdir, write
from test_autocontinue_park import Fleet

from agentickit.autocontinue import RESTART_OPTIONS, note_interrupted, settle_interrupted
from agentickit.events import EventLog
from agentickit.models import Task, TaskStatus
from _support import backlog, board_status, init_repo


class Settle(unittest.TestCase):
    def test_restart_marks_runs_interrupted_and_keeps_one_note(self):
        with tempdir() as d:
            w = init_repo(Path(d) / "repo")
            backlog(w, [("A-1", "in_progress", "m1")])
            brief = w / ".brain" / "briefs" / "A-1.md"
            write(brief, "## Supervisor answer\nUse the v2 API.\n\n## Interrupted run 0ld0ld00 (2026-10-27 10:00 local)\n"
                         "The daemon restarted while this run was live. Check `git status` in the worktree before redoing work.\n")
            log = EventLog(Path(d) / "events.db")
            try:
                t = Task(title="A-1: thing", initial_agent="manager", initial_prompt="p")
                t.status = TaskStatus.running
                log.upsert_task(t)
                live = Task(title="B-1: live", initial_agent="manager", initial_prompt="p")
                live.status = TaskStatus.running
                log.upsert_task(live)
                self.assertEqual(settle_interrupted(log, w, {live.id}, ".brain/briefs"), [t.id])
                got = log.get_task(t.id)
                self.assertEqual(got.status, TaskStatus.cancelled)
                self.assertEqual(got.artifacts["interrupted"]["reason"], "daemon restarted while the run was live")
                self.assertEqual(log.get_task(live.id).status, TaskStatus.running)       # a live run is left alone
                self.assertEqual(board_status(w, "A-1"), "todo")
                text = brief.read_text(encoding="utf-8")
                self.assertEqual(text.count("## Interrupted run"), 1)
                self.assertIn(f"## Interrupted run {t.id[:8]}", text)
                self.assertIn("not evidence that the ticket is done", text)
                self.assertIn("Use the v2 API.", text)                                    # other notes kept
            finally:
                log.close()

    def test_note_on_an_empty_brief(self):
        with tempdir() as d:
            p = Path(d) / "briefs" / "X-1.md"
            note_interrupted(p, "abcdef123456", "sess-1")
            note_interrupted(p, "fedcba654321")
            text = p.read_text(encoding="utf-8")
            self.assertEqual(text.count("## Interrupted run"), 1)
            self.assertTrue(text.startswith("## Interrupted run fedcba65"))


class Requeue(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.f = Fleet(Path(self._tmp.name), ["A-1", "B-1"], {"A-1": "m1", "B-1": "m2"}, cap=3)

    def tearDown(self):
        self._tmp.cleanup()

    def _cut_off(self, ticket):
        t = self.f.end(ticket, status=TaskStatus.cancelled, board="todo")
        t.artifacts["interrupted"] = {"reason": "daemon restarted while the run was live"}
        return t

    def _cards(self):
        return [e for e in self.f.log.events if str(getattr(e.type, "value", e.type)) == "hook.permission"
                and str((e.data or {}).get("id", "")).startswith("restart-")]

    def test_interrupted_run_holds_for_you(self):
        f = self.f
        f.cfg["lanes"]["main"] = ["A-1"]
        f.tick()
        self.assertEqual(f.started, ["A-1"])
        first = f.task_of("A-1")
        self._cut_off("A-1")
        f.tick()
        self.assertTrue(f.ac.state["stopped"])                                          # nothing restarts on its own
        self.assertIn("cut off by a daemon restart", f.ac.state["stopped_reason"])
        self.assertEqual(f.started, ["A-1"])
        self.assertEqual(next(e["outcome"] for e in f.ac.state["started_log"] if e["task"] == first.id), "interrupted")
        cards = self._cards()
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].data["options"], RESTART_OPTIONS)
        self.assertIn("A-1", cards[0].data["question"])
        f.ac.resume()                                                                   # your "resume auto-continue"
        f.tick()
        self.assertEqual(f.started, ["A-1", "A-1"])

    def test_one_card_per_restart_lists_every_ticket(self):
        f = self.f
        f.ac._requeued("A-1", "t-a", {}); f.ac._requeued("B-1", "t-b", {})
        ids = {c.data["id"] for c in self._cards()}
        self.assertEqual(len(ids), 1)
        self.assertIn("B-1", self._cards()[-1].data["detail"])

    def test_a_cancel_by_you_still_stops(self):
        f = self.f
        f.tick()
        f.end("A-1", status=TaskStatus.cancelled)
        f.tick()
        self.assertTrue(f.ac.state["stopped"])
        self.assertIn("A-1 cancelled", f.ac.state["stopped_reason"])
        self.assertEqual(self._cards(), [])

if __name__ == "__main__":
    unittest.main()
