"""v0.80.14: a merge that conflicts goes back to its branch to be resolved — it is not put in front of you (approving
could only fail; rejecting parked the ticket), and a merge inside a ticket's own folder never asks (seen live: a ticket
resolving a conflict was stopped by a card for the same conflict)."""
from __future__ import annotations

import unittest
from pathlib import Path

from _support import KitRepo, board_status, commit, git, tempdir

from agentickit import merges as MG

LEDGER = ["- code | PASS | {sha} | tests green", "- review | PASS | {sha} | reviewer read the diff"]


class Names(unittest.TestCase):
    def test_only_the_files_are_counted(self):
        out = ("abc123\nPackages/x/Tests.asmdef\n\nAuto-merging Packages/x/Tests.asmdef\n"
               "CONFLICT (content): Merge conflict in Packages/x/Tests.asmdef\n")
        self.assertEqual(MG._conflict_names(out), ["Packages/x/Tests.asmdef"])
        self.assertEqual(MG._conflict_names("abc\n"), ["(conflict)"])
        self.assertEqual(MG.merge_failure_kind(MG.conflict_error("master", ["a.txt"])), "conflict")


class Conflicts(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()

    def tearDown(self):
        self.kit.close(); self._tmp.cleanup()

    def _result(self, k, task):
        return k.log.get_task(task.id).artifacts["result"]

    def test_a_known_conflict_goes_back_without_a_card(self):
        self.kit = k = KitRepo(Path(self._tmp.name), auto_merge=False)
        k.work({"shared.txt": "the ticket's line\n"}, LEDGER)
        commit(k.repo, "another ticket landed first", {"shared.txt": "someone else's line\n"})
        task = k.complete()
        r = self._result(k, task)
        self.assertEqual(r["outcome"], "handoff", r)
        self.assertIn("CONFLICT (content)", r["reason"]); self.assertIn("shared.txt", r["reason"]); self.assertIn("git merge dev", r["reason"])
        self.assertEqual([g for g in k.gates.all() if g.get("status") == "pending"], [])
        self.assertEqual(board_status(k.repo, k.ticket), "handoff")
        self.assertFalse(k.merged())

    def test_rejecting_a_card_that_conflicts_sends_it_to_be_resolved(self):
        self.kit = k = KitRepo(Path(self._tmp.name), auto_merge=False)
        k.work({"shared.txt": "the ticket's line\n"}, LEDGER)
        task = k.complete()
        gid = self._result(k, task)["merge"]["gate"]
        commit(k.repo, "another ticket landed while the card waited", {"shared.txt": "someone else's line\n"})
        r = k.merges.decide(gid, False)
        self.assertTrue(r.get("resolve"), r)
        self.assertEqual(board_status(k.repo, k.ticket), "handoff")

    def test_rejecting_a_clean_card_still_parks_the_ticket(self):
        self.kit = k = KitRepo(Path(self._tmp.name), auto_merge=False)
        k.work({"docs/notes.md": "docs\n"}, LEDGER)
        task = k.complete()
        r = k.merges.decide(self._result(k, task)["merge"]["gate"], False)          # no note: nothing to fix — parked
        self.assertFalse(r.get("resolve")); self.assertFalse(r.get("rework"))
        self.assertEqual(board_status(k.repo, k.ticket), "blocked")

    def test_rejecting_with_a_note_sends_it_back_for_a_fix(self):
        self.kit = k = KitRepo(Path(self._tmp.name), auto_merge=False)
        k.work({"docs/notes.md": "docs\n"}, LEDGER)
        task = k.complete()
        r = k.merges.decide(self._result(k, task)["merge"]["gate"], False, "the menu is missing the back button")
        self.assertTrue(r.get("rework"), r)
        self.assertEqual(board_status(k.repo, k.ticket), "handoff")
        runs = [e for e in k.log.list_events(task.id) if str(getattr(e.type, "value", e.type)) == "run.result"]
        self.assertIn("the menu is missing the back button", runs[-1].data["reason"])

    def _sync(self, k, folder):
        return k.merges.handle_request({"cwd": str(folder), "proto": 2, "command": "git merge dev", "session": "s1",
                                        "merges": [{"sub": "merge", "args": ["dev"], "dir": str(folder)}]})

    def test_a_merge_inside_the_tickets_own_folder_never_asks(self):
        self.kit = k = KitRepo(Path(self._tmp.name), auto_merge=False)
        own = k.repo / ".agentickit" / "worktrees" / "pool-1"
        git(k.repo, "worktree", "add", "-q", "-b", "afk/E9-T2", str(own), "dev")
        commit(own, "E9-T2: work", {"shared.txt": "the ticket's line\n"})
        commit(k.repo, "landed first", {"shared.txt": "someone else's line\n"})          # dev now conflicts with the branch
        r = self._sync(k, own)
        self.assertEqual(r["status"], "approved", r)
        self.assertEqual(r["kind"], "sync")
        k.work({"docs/notes.md": "docs\n"}, LEDGER)
        self.assertEqual(self._sync(k, k.wt)["status"], "pending")                       # a folder that is not the kit's: as before


if __name__ == "__main__":
    unittest.main()
