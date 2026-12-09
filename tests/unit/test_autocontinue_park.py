"""Changes 1 + 3: a pending kit merge keeps auto-continue running (lane freed, module
reserved), and a blocked / not-merged run parks its ticket instead of halting the fleet."""
from __future__ import annotations

import unittest
from pathlib import Path

from _support import FakeLog, KitRepo, backlog, board_status, init_repo, tempdir, write

from agentickit import native
from agentickit.autocontinue import AutoContinue, park_ticket
from agentickit.backlog import load_backlog
from agentickit.models import Task, TaskStatus
from agentickit.native import FleetState, _sync_backlog_status
from agentickit.needs_human import NeedsHuman


class Fleet:
    """AutoContinue over fakes: tasks in a dict, a fake gate registry, a real BACKLOG.md and the
    real park action. `end()` plays the part of NativeRunner finishing a run."""

    def __init__(self, root: Path, lanes: list[str], modules: dict, cap: int = 3):
        self.root = init_repo(root)
        backlog(self.root, [(t, "todo", modules[t]) for t in lanes])
        self.tasks: dict[str, Task] = {}
        self.gates: dict[str, dict] = {}
        self.landed: set[str] = set()
        self.started: list[str] = []
        self.log = FakeLog()
        self.cfg = {"enabled": True,
                    "hours": {"start": "00:00", "end": "00:00", "start_min": 0, "end_min": 0},
                    "lanes": {"main": list(lanes), "small": []},
                    "brief_rules": ".brain/auto-brief.md", "brief_dir": ".brain/briefs",
                    "poll_seconds": 10, "max_consecutive_failures": cap,
                    "configured": True, "warnings": []}
        self.ac = AutoContinue(
            self.log, self.root, FleetState(),
            cfg_fn=lambda: self.cfg,
            backlog_fn=lambda: load_backlog(self.root / "BACKLOG.md"),
            list_tasks_fn=lambda statuses: [t for t in self.tasks.values() if t.status in statuses],
            get_task_fn=self.tasks.get,
            start_fn=self._start,
            is_live_fn=lambda t: t.status == TaskStatus.running,
            queue_paused_fn=lambda: False,
            merge_landed_fn=lambda ticket, task=None: ticket in self.landed,
            sync_board_fn=lambda ticket: _sync_backlog_status(self.root, ticket, "done"),
            gate_fn=self.gates.get,
            park_fn=lambda ticket, note: park_ticket(self.root, ticket, note))

    def _start(self, title, prompt, module):
        t = Task(title=title, initial_agent="manager", initial_prompt=prompt, module=module)
        t.status = TaskStatus.running
        self.tasks[t.id] = t
        ticket = title.split(":")[0]
        _sync_backlog_status(self.root, ticket, "in_progress")     # native.run() does this
        self.started.append(ticket)
        return t

    def tick(self):
        self.ac._last_start = 0.0            # skip the poll_seconds rate limit
        self.ac.tick()

    def task_of(self, ticket) -> Task:
        return [t for t in self.tasks.values() if t.title.startswith(ticket + ":")][-1]

    def end(self, ticket, status=TaskStatus.completed, result=None, failure=None, board=None):
        t = self.task_of(ticket)
        t.status = status
        if result is not None:
            t.artifacts["result"] = result
        if failure is not None:
            t.artifacts["failure"] = failure
        if board:
            _sync_backlog_status(self.root, ticket, board)
        return t

    def pending(self, ticket, gid):
        t = self.end(ticket, result={"outcome": "complete", "branch": f"afk/{ticket}",
                                     "merge": {"pending": "gate", "gate": gid}})
        self.gates[gid] = {"id": gid, "status": "pending", "task_id": t.id, "message": ""}
        return t

    def eligible(self, ticket):
        bl = load_backlog(self.root / "BACKLOG.md")
        occ, modules, _ = self.ac._occupancy(self.cfg)
        return self.ac._eligible(ticket, self.cfg, bl, occ, modules)[:2]

    def outcome(self, ticket):
        task = self.task_of(ticket)
        return next(e["outcome"] for e in self.ac.state["started_log"] if e["task"] == task.id)

    def ledger(self, ticket) -> str:
        p = self.root / ".brain" / "runs" / f"{ticket}.md"
        return p.read_text(encoding="utf-8") if p.exists() else ""


class PendingMergeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()

    def tearDown(self):
        self._tmp.cleanup()

    def test_pending_merge_frees_the_lane_and_reserves_the_module(self):
        f = Fleet(Path(self._tmp.name), ["A-1", "B-1", "C-1"], {"A-1": "m1", "B-1": "m1", "C-1": "m2"})
        f.tick()
        self.assertEqual(f.started, ["A-1"])
        f.pending("A-1", "g0001")
        f.tick()
        self.assertFalse(f.ac.state["stopped"], f.ac.state["stopped_reason"])
        self.assertEqual(f.started, ["A-1", "C-1"], "B-1 shares A-1's module; C-1 takes the free lane")
        self.assertEqual(f.outcome("A-1"), "merge pending")
        self.assertEqual([p["ticket"] for p in f.ac.status()["pending_merge"]], ["A-1"])
        ok, why = f.eligible("B-1")
        self.assertFalse(ok)
        self.assertIn("module 'm1' reserved: A-1 kit merge pending", why)
        # the gate lands (NativeRunner.kit_merge_landed settles the task row)
        f.task_of("A-1").artifacts["result"]["merge"] = {"commit": "abc123", "how": "kit", "gate": "g0001"}
        f.gates["g0001"]["status"] = "approved"
        f.tick()
        self.assertEqual(f.outcome("A-1"), "merged")
        self.assertEqual(board_status(f.root, "A-1"), "done")
        self.assertEqual(f.ac.state["pending_merge"], {})
        self.assertEqual(f.eligible("B-1"), (True, ""))

    def test_rejected_gate_parks_as_not_merged_and_the_fleet_continues(self):
        f = Fleet(Path(self._tmp.name), ["A-1", "B-1"], {"A-1": "m1", "B-1": "m2"})
        f.tick()
        f.pending("A-1", "g0001")
        f.tick()
        self.assertEqual(f.started, ["A-1", "B-1"])
        f.gates["g0001"].update(status="rejected", message="not this week")
        f.tick()
        self.assertFalse(f.ac.state["stopped"])
        self.assertEqual(board_status(f.root, "A-1"), "blocked")
        self.assertTrue(f.outcome("A-1").startswith("parked: not merged — kit merge gate g0001 rejected"))
        self.assertEqual(len(f.ac.state["failure_streak"]), 1)
        self.assertIn("NEEDS HUMAN: [INFO] A-1 parked by auto-continue: not merged", f.ledger("A-1"))
        cards = [c for c in NeedsHuman(FakeLog(), f.root).scan() if c["ticket"] == "A-1"]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["kind"], "info")
        self.assertIn("rejected: not this week", cards[0]["question"])
        self.assertTrue(any(n["kind"] == "parked" and n["loud"] for n in f.ac.feed()["notices"]))

    def test_gate_lost_with_a_daemon_restart_parks(self):
        f = Fleet(Path(self._tmp.name), ["A-1", "B-1"], {"A-1": "m1", "B-1": "m2"})
        f.tick()
        f.pending("A-1", "g0001")
        f.gates["g0001"]["task_id"] = "someone-else"      # gate ids restart: a new, unrelated g0001
        f.tick()
        self.assertEqual(board_status(f.root, "A-1"), "blocked")
        self.assertIn("is gone (daemon restarted?)", f.outcome("A-1"))
        self.assertFalse(f.ac.state["stopped"])

    def test_failed_kit_merge_parks(self):
        f = Fleet(Path(self._tmp.name), ["A-1"], {"A-1": "m1"})
        f.tick()
        f.pending("A-1", "g0001")
        f.tick()
        f.task_of("A-1").artifacts["result"]["merge"] = {"failed": "failed", "error": "CONFLICT", "gate": "g0001"}
        f.tick()
        self.assertIn("kit merge failed: CONFLICT", f.outcome("A-1"))
        self.assertEqual(board_status(f.root, "A-1"), "blocked")


class ParkTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()

    def tearDown(self):
        self._tmp.cleanup()

    def fleet(self, n=4, cap=3) -> Fleet:
        ids = [f"T-{i}" for i in range(1, n + 1)]
        return Fleet(Path(self._tmp.name), ids, {t: f"m{i}" for i, t in enumerate(ids)}, cap=cap)

    def test_blocked_parks_keeps_cards_and_three_in_a_row_stop(self):
        f = self.fleet()
        f.tick()
        write(f.root / ".brain" / "runs" / "T-1.md", "NEEDS HUMAN: [DECISION] which API? | OPTIONS: a | b\n")
        f.end("T-1", result={"outcome": "blocked", "reason": "need a decision",
                             "questions": ["which API?"]}, board="blocked")
        f.tick()
        self.assertFalse(f.ac.state["stopped"])
        self.assertEqual(f.started, ["T-1", "T-2"])
        self.assertEqual(f.ledger("T-1"), "NEEDS HUMAN: [DECISION] which API? | OPTIONS: a | b\n",
                         "a BLOCKED run's own cards are left exactly as they are")
        # HANDOFF at its cap (the kit escalated it to blocked)
        f.end("T-2", result={"outcome": "blocked", "escalated": True, "handoffs": 3, "cap": 2,
                             "reason": "stuck", "questions": ["T-2 escalated after 3 handoffs"]},
              board="blocked")
        f.tick()
        self.assertEqual(f.started, ["T-1", "T-2", "T-3"])
        self.assertIn("escalated after 3 handoffs", f.outcome("T-2"))
        # completed with no merge and no result block
        f.end("T-3")
        f.tick()
        self.assertTrue(f.ac.state["stopped"])
        self.assertIn("3 consecutive runs parked or failed (T-1, T-2, T-3)", f.ac.state["stopped_reason"])
        self.assertEqual(f.ac.state["stopped_ticket"], "T-3")
        self.assertEqual(f.started, ["T-1", "T-2", "T-3"], "nothing new starts once stopped")
        for t in ("T-1", "T-2", "T-3"):
            self.assertEqual(board_status(f.root, t), "blocked")
        self.assertIn("[INFO] T-3 parked by auto-continue: completed but not merged", f.ledger("T-3"))
        # resume: the streak starts afresh and the next ticket runs
        f.ac.resume()
        f.tick()
        self.assertEqual(f.started[-1], "T-4")
        self.assertEqual(f.ac.state["failure_streak"], [])

    def test_a_merge_resets_the_streak(self):
        f = self.fleet(n=3, cap=2)
        f.tick()
        f.end("T-1", result={"outcome": "blocked", "reason": "x"}, board="blocked")
        f.tick()
        f.landed.add("T-2")
        f.end("T-2", result={"outcome": "complete", "merge": {"commit": "abc", "how": "kit"}})
        f.tick()
        self.assertEqual(f.ac.state["failure_streak"], [])
        f.end("T-3", result={"outcome": "blocked", "reason": "y"}, board="blocked")
        f.tick()
        self.assertFalse(f.ac.state["stopped"])
        self.assertEqual(f.ac.state["failure_streak"], ["T-3"])

    def test_handoff_under_cap_is_requeued_not_parked(self):
        f = self.fleet(n=2)
        f.tick()
        f.end("T-1", result={"outcome": "handoff", "reason": "context 80%", "handoffs": 1, "cap": 2},
              board="handoff")
        f.tick()
        self.assertFalse(f.ac.state["stopped"])
        self.assertEqual(f.ac.state["failure_streak"], [])
        self.assertEqual(board_status(f.root, "T-1"), "in_progress", "restarted from its handoff")
        self.assertEqual(f.started, ["T-1", "T-1"])

    def test_infra_failures_stop_at_once(self):
        cases = [({"failure": {"class": "limit", "detail": "usage limit"},
                   "result": {"outcome": "paused", "reset_at": "17:00"}}, "usage limit (resets 17:00)"),
                 ({"failure": {"class": "infra", "detail": "network / infrastructure error"}},
                  "backend unavailable"),
                 ({"failure": {"class": "agent", "detail": "non-zero exit (1)"}}, "(no result block)"),
                 ({}, "run failed (no result block)")]
        for arts, want in cases:
            with self.subTest(want=want):
                with tempdir() as d:
                    f = Fleet(Path(d), ["T-1", "T-2"], {"T-1": "m1", "T-2": "m2"})
                    f.tick()
                    f.end("T-1", status=TaskStatus.failed, result=arts.get("result"),
                          failure=arts.get("failure"), board="todo")
                    f.tick()
                    self.assertTrue(f.ac.state["stopped"])
                    self.assertIn(want, f.ac.state["stopped_reason"])
                    self.assertEqual(f.started, ["T-1"])
                    self.assertEqual(f.ac.state["failure_streak"], [])

    def test_failed_run_with_a_result_block_parks(self):
        f = self.fleet(n=2)
        f.tick()
        f.end("T-1", status=TaskStatus.failed, result={"outcome": "blocked", "reason": "crashed late"})
        f.tick()
        self.assertFalse(f.ac.state["stopped"])
        self.assertEqual(f.outcome("T-1"), "parked: run failed — crashed late")
        self.assertEqual(board_status(f.root, "T-1"), "blocked")
        self.assertEqual(f.started, ["T-1", "T-2"])

    def test_cancel_still_stops(self):
        f = self.fleet(n=2)
        f.tick()
        f.end("T-1", status=TaskStatus.cancelled, board="todo")
        f.tick()
        self.assertTrue(f.ac.state["stopped"])
        self.assertIn("T-1 cancelled", f.ac.state["stopped_reason"])

    def test_park_ticket(self):
        root = init_repo(Path(self._tmp.name) / "r")
        backlog(root, [("T-9", "in_progress", "m")])
        park_ticket(root, "T-9", "")
        self.assertEqual(board_status(root, "T-9"), "blocked")
        self.assertFalse((root / ".brain" / "runs" / "T-9.md").exists(), "no card without a note")
        park_ticket(root, "T-9", "parked by auto-continue: gate | rejected")
        text = (root / ".brain" / "runs" / "T-9.md").read_text(encoding="utf-8")
        self.assertIn("NEEDS HUMAN: [INFO] T-9 parked by auto-continue: gate / rejected", text)
        self.assertNotIn("|", text, "a card line must never look like a ledger verdict row")


class PendingMergeEndToEnd(unittest.TestCase):
    """A real kit merge gate (auto_merge off, so it waits for the human) watched through the
    real GateStore: approve -> merged; reject -> parked."""

    def setUp(self):
        self._tmp = tempdir()
        self.kit = KitRepo(Path(self._tmp.name), auto_merge=False)
        self.kit.work({"docs/n.md": "docs\n"}, ["- code | PASS | {sha} | tests green",
                                                 "- review | PASS | {sha} | reviewer: clean"])
        self.task = self.kit.complete()
        self.gid = self.task.artifacts["result"]["merge"]["gate"]
        kit = self.kit

        def merge_landed(ticket, task=None):          # as the daemon wires it
            if board_status(kit.repo, ticket) == "done":
                return True
            branch = ((task.artifacts or {}).get("result") or {}).get("branch") if task else None
            return bool(native._merge_landed(kit.repo, ticket, task.created_at, branch=branch))

        self.ac = AutoContinue(
            kit.log, kit.repo, kit.fleet,
            cfg_fn=lambda: {"max_consecutive_failures": 3},
            backlog_fn=lambda: load_backlog(kit.repo / "BACKLOG.md"),
            list_tasks_fn=lambda st: kit.log.list_tasks_with_status([s.value for s in st]),
            get_task_fn=kit.log.get_task, start_fn=None, is_live_fn=lambda t: False,
            queue_paused_fn=lambda: False, merge_landed_fn=merge_landed,
            sync_board_fn=lambda ticket: _sync_backlog_status(kit.repo, ticket, "done"),
            gate_fn=kit.gates.get, park_fn=lambda ticket, note: park_ticket(kit.repo, ticket, note))
        self.ac.state["watched"] = [self.task.id]

    def tearDown(self):
        self.kit.close()
        self._tmp.cleanup()

    def test_approve_lands_and_settles(self):
        self.ac._check_watch()
        self.assertIn(self.task.id, self.ac.state["pending_merge"])
        self.assertFalse(self.ac.state["stopped"])
        self.ac._check_watch()                         # still pending: nothing changes
        self.assertIn(self.task.id, self.ac.state["pending_merge"])
        self.assertEqual(self.kit.merges.decide(self.gid, True)["status"], "merged")
        row = self.kit.log.get_task(self.task.id)
        self.assertTrue(row.artifacts["result"]["merge"]["commit"], "kit_merge_landed settles the task row")
        self.ac._check_watch()
        self.assertEqual(self.ac.state["pending_merge"], {})
        self.assertEqual(board_status(self.kit.repo, "E9-T1"), "done")
        self.assertTrue(self.kit.merged())
        self.assertFalse(self.ac.state["stopped"])

    def test_reject_parks(self):          # v0.80.15: without a note — a note sends it back for that fix (next test)
        self.ac._check_watch()
        self.kit.merges.decide(self.gid, False, "")
        self.ac._check_watch()
        self.assertEqual(self.ac.state["pending_merge"], {})
        self.assertEqual(board_status(self.kit.repo, "E9-T1"), "blocked")
        self.assertIn("rejected by you", self.ac.state["parked"][-1]["reason"])
        self.assertFalse(self.kit.merged())
        self.assertFalse(self.ac.state["stopped"])

    def test_reject_with_a_note_goes_back_and_is_not_parked(self):
        self.ac._check_watch()
        self.kit.merges.decide(self.gid, False, "needs a design review")
        self.ac._check_watch()
        self.assertEqual(self.ac.state["pending_merge"], {})
        self.assertEqual(board_status(self.kit.repo, "E9-T1"), "handoff")
        self.assertFalse(self.ac.state["parked"] and "needs a design review" in self.ac.state["parked"][-1]["reason"])
        self.assertFalse(self.kit.merged())
        self.assertFalse(self.ac.state["stopped"])


if __name__ == "__main__":
    unittest.main()
